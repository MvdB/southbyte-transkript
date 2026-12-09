#!/usr/bin/env python3
"""Weboberflaeche: Audio hochladen, Sprecher trennen, Transkript nachfuellen.

Der Ablauf ist bewusst zweistufig und fuer den Nutzer sichtbar:

  1. POST /api/diarisieren  -> Segmente kommen SOFORT zurueck, die Zeitachse
     steht also nach wenigen Sekunden.
  2. POST /api/transkript   -> je Segment einzeln, das Protokoll fuellt sich
     Zeile fuer Zeile.

So sieht man etwas, bevor die lange Arbeit fertig ist — und ein Fehler in der
Transkription kostet nicht die Diarisierung.

Theming zur Laufzeit ueber THEME=<name>. Eingebaut ist nur "southbyte";
eigene Themen bringt der Betrieb in THEMEN_PFAD mit (Datei <name>.json plus
assets/). Kein Umschalten in der Oberflaeche: ein Betrieb mit eigenem
Erscheinungsbild soll nicht versehentlich ein fremdes zeigen.

Sicherheit ohne Anmeldung: Wer die Oberflaeche erreicht, darf sie nutzen. Es
gibt deshalb keine Sitzungen und keine Cookies, die man stehlen koennte. Eine
Aufnahme ist nur ueber ihre Kennung erreichbar — 256 Bit Zufall, die nur der
hochladende Browser kennt, nur im Koerper von POST-Anfragen unterwegs (nie in
einer URL, also nie in einem Zugriffsprotokoll) und mit der Aufnahme nach
Gebrauch geloescht. Geprueft von pruefung/sicherheit.py.

Ohne Anmeldung zaehlt auch, dass niemand den Dienst fuer alle lahmlegt: jede
POST-Anfrage hat eine Groessengrenze, die vor dem Lesen greift; Diarisierung
und Transkript haben eine feste Zahl Plaetze, darueber gibt es sofort 503; ein
Browser, der auflegt, gibt seinen Platz frei. Die ASR bekommt nur das Fenster
eines Beitrags, nicht jedes Mal die ganze Aufnahme.

Fuer Maschinen gibt es zusaetzlich POST /v1/audio/transcriptions in der Form
der OpenAI-Schnittstelle (Open WebUI, der MCP-Server in mcp/): dieselben
Schritte am Stueck auf dem Server. Diese Tuer gibt es nur mit Schluessel
(API_SCHLUESSEL); er wird geprueft, bevor ein Byte des Uploads gelesen ist.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import math
import os
import re
import secrets
import shutil
import sys
import time
import wave
from array import array
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException

HIER = Path(__file__).resolve().parent
THEME = os.environ.get("THEME", "southbyte")
# Eigene Themen liegen ausserhalb des Images; ein gleichnamiges dort gewinnt.
THEMEN_PFAD = Path(os.environ.get("THEMEN_PFAD", "/themen"))
if not re.fullmatch(r"[a-z0-9_-]{1,40}", THEME):
    raise SystemExit(f"THEME {THEME!r}: nur a-z, 0-9, _ und -")


def themenordner() -> Path:
    """Wo das gewaehlte Thema liegt: erst der mitgebrachte Ordner, dann eingebaut."""
    if (THEMEN_PFAD / f"{THEME}.json").is_file():
        return THEMEN_PFAD
    return HIER / "themes"
DIARISIERUNG = os.environ.get("DIARISIERUNG_URL", "http://kombi:8020")
ASR = os.environ.get("ASR_URL", "http://kombi:8021")
MAX_MB = int(os.environ.get("MAX_MB", "200"))
ABLAGE = Path(os.environ.get("ABLAGE", "/ablage"))
# Wie lange eine hochgeladene Aufnahme liegen bleibt. Sie muss die Sitzung
# ueberleben, weil die Transkription sie Segment fuer Segment braucht — aber
# keinen Tag laenger. Die Fusszeile nennt genau diesen Wert; wer ihn aendert,
# aendert damit auch die Zusage an den Nutzer.
AUFBEWAHRUNG_H = float(os.environ.get("AUFBEWAHRUNG_H", "6"))
# Zwei Beitraege desselben Sprechers hintereinander sind ein Beitrag. Die
# Aufeinanderfolgende Beitraege desselben Sprechers werden im Protokoll zu
# einem, solange niemand anderes dazwischen spricht, auch ueber lange Pausen.
# Die ASR hoert davon nur Abschnitte: Pausen bis MAX_LUECKE_S bleiben drin
# (Saetze ueber Atempausen bleiben ganz), laengere Stille schneidet sie heraus.
MAX_LUECKE_S = float(os.environ.get("MAX_LUECKE_S", "2.0"))
# Obergrenze fuer alle gleichzeitig liegenden Aufnahmen zusammen. Ohne sie
# fuellen ein paar grosse Uploads das Volume — unter Kubernetes wird der Pod
# dann wegen seines emptyDir-Limits geraeumt, fuer alle.
ABLAGE_MAX_MB = int(os.environ.get("ABLAGE_MAX_MB", "2000"))
# secrets.token_urlsafe(32): 43 Zeichen aus [A-Za-z0-9_-]. Alles andere wird
# abgewiesen, bevor es einen Dateipfad beruehrt.
KENNUNG = re.compile(r"^[A-Za-z0-9_-]{43}$")
# Sprache "auto": die ASR erkennt die Sprache je Beitrag selbst — aber erst ab
# AUTO_MIN_S Sekunden. Darunter fehlt ihr der Anhalt: gemessen am 06.12. wurde
# ein einzelnes "Ja." als Niederlaendisch erkannt und "Passt das so?" als
# Koreanisch. Kurze Beitraege uebernehmen deshalb die zuletzt erkannte Sprache
# DESSELBEN Sprechers, ersatzweise die zuletzt erkannte ueberhaupt, ganz am
# Anfang SPRACHE_VORGABE.
AUTO_MIN_S = float(os.environ.get("AUTO_MIN_S", "2.0"))
SPRACHE_VORGABE = os.environ.get("SPRACHE_VORGABE", "de")
# Optional die Sprachen, die in den Besprechungen ueberhaupt vorkommen, etwa
# "de,en". Erkennt die ASR etwas anderes, gilt das als Fehlgriff und der
# Beitrag laeuft noch einmal mit der uebernommenen Sprache. Leer = alle.
SPRACHEN_ERLAUBT = {x.strip().lower() for x in os.environ.get("SPRACHEN_ERLAUBT", "").split(",")
                    if x.strip()}
SPRACHE = re.compile(r"^(auto|[a-z]{2,3}(-[A-Za-z]{2})?)$")
# Laengste Aufnahme; dieselbe Grenze pruefen die Modelldienste beim Umwandeln.
# Hier begrenzt sie, wie gross die WAV-Fassung werden darf, die zurueckkommt.
MAX_DAUER_S = float(os.environ.get("MAX_DAUER_S", "14400"))
RATE = 16000
# Gleichzeitige Arbeit. Ohne Grenze reichen ein paar parallele Uploads, um
# Speicher und Platte der Oberflaeche zu sprengen (gemessen: sechs Uploads zu
# 190 MB ueberschritten 1 GiB). Wer darueber kommt, bekommt sofort 503, noch
# bevor sein Upload gelesen ist. Die Oberflaeche transkribiert Beitrag fuer
# Beitrag nacheinander; GLEICHZEITIG_TEXT ist also die Zahl gleichzeitiger Nutzer.
GLEICHZEITIG = int(os.environ.get("GLEICHZEITIG", "3"))
GLEICHZEITIG_TEXT = int(os.environ.get("GLEICHZEITIG_TEXT", "4"))
# Alle POSTs ausser dem Upload tragen nur Kennung, Zeiten und Sprache.
KLEIN = 64 * 1024
# Laenger als das darf ein Upload zwischen zwei Paketen nicht stocken, sonst
# halten ein paar absichtlich langsame Verbindungen alle Plaetze besetzt.
KOERPER_PAUSE_S = float(os.environ.get("KOERPER_PAUSE_S", "60"))
# Die ASR bekommt nur das Fenster eines Beitrags, ausgeschnitten aus der
# WAV-Fassung, mit einem Rand, den sie selbst noch einmal zuschneidet (RAND der
# Dienste, 0,3 s). Lange Beitraege, etwa ein Vortrag, gehen in Stuecken bis
# FENSTER_MAX_S, geschnitten an der leisesten Stelle davor.
FENSTER_MAX_S = max(60.0, float(os.environ.get("FENSTER_MAX_S", "600")))
FENSTER_RAND_S = 1.0

# Maschinen-Schnittstelle in der Form von OpenAI. Ohne Schluessel gibt es sie
# nicht (404): eine neue Tuer soll niemand unbemerkt offen betreiben. Eigener
# Schluessel statt der Anmeldung der Oberflaeche, damit sie erreichbar bleibt,
# wenn die Oberflaeche hinter einem Anmeldeproxy steht.
API_PFAD = "/v1/audio/transcriptions"
API_FORMATE = {"json", "text", "verbose_json", "srt", "vtt"}
# Ganze Anfragen ueber diese Tuer zugleich, Upload eingeschlossen. Im Lauf
# teilen sie sich die Plaetze fuer Diarisierung und Text mit der Oberflaeche.
GLEICHZEITIG_API = int(os.environ.get("GLEICHZEITIG_API", "2"))


def api_schluessel() -> bytes | None:
    wert = os.environ.get("API_SCHLUESSEL", "").strip()
    if not wert:
        return None
    if len(wert) < 32 or not re.fullmatch(r"[\x21-\x7e]+", wert):
        raise SystemExit("API_SCHLUESSEL: mindestens 32 Zeichen, nur sichtbare ASCII-Zeichen "
                         "(etwa: openssl rand -hex 32)")
    return wert.encode()


API_SCHLUESSEL = api_schluessel()

def zusammenfuegen(segmente: list[dict]) -> list[dict]:
    """Aufeinanderfolgende Beitraege desselben Sprechers zu einem machen.

    "abschnitte" haelt fest, wo darin gesprochen wird: Teile mit Pausen bis
    MAX_LUECKE_S gehoeren zu einem Abschnitt, laengere Pausen trennen."""
    raus: list[dict] = []
    for s in sorted(segmente, key=lambda x: x["start"]):
        vor = raus[-1] if raus else None
        if vor and vor["sprecher"] == s["sprecher"]:
            letzter = vor["abschnitte"][-1]
            if s["start"] - letzter[1] <= MAX_LUECKE_S:
                letzter[1] = max(letzter[1], s["ende"])
            else:
                vor["abschnitte"].append([s["start"], s["ende"]])
            vor["ende"] = max(vor["ende"], s["ende"])
            # Ein Modelldienst darf den Text gleich mitliefern; sonst kommt er je Beitrag.
            text = " ".join(t for t in (vor.get("text"), s.get("text")) if t)
            if text:
                vor["text"] = text
            vor["teile"] = vor.get("teile", 1) + 1
        else:
            raus.append({**s, "abschnitte": [[s["start"], s["ende"]]]})
    return raus


def aufraeumen() -> int:
    """Aufnahmen loeschen, die aelter sind als die zugesagte Aufbewahrung."""
    if not ABLAGE.exists():
        return 0
    grenze = time.time() - AUFBEWAHRUNG_H * 3600
    weg = 0
    for f in ABLAGE.iterdir():
        try:
            if f.is_file() and f.stat().st_mtime < grenze:
                f.unlink()
                weg += 1
        except OSError:
            pass  # eine Datei, die gerade gelesen wird, faellt beim naechsten Mal
    return weg


async def waechter() -> None:
    while True:
        weg = aufraeumen()
        if weg:
            print(f"[aufraeumen] {weg} Datei(en) aelter als {AUFBEWAHRUNG_H} h geloescht",
                  flush=True)
        await asyncio.sleep(900)


@contextlib.asynccontextmanager
async def lebenslauf(_: FastAPI):
    """Solange der Dienst laeuft, raeumt der Waechter im Hintergrund auf."""
    aufgabe = asyncio.create_task(waechter())
    yield
    aufgabe.cancel()


# Keine automatische API-Doku: ohne Anmeldung soll niemand eine Bedienungs-
# anleitung der Schnittstellen abholen koennen.
app = FastAPI(title="southbyte-transkript", lifespan=lebenslauf,
              docs_url=None, redoc_url=None, openapi_url=None)

# Nur eigene Skripte, Stile und Verbindungen. blob: fuer den Player (die
# Aufnahme bleibt im Browser) und die Downloads, data: fuer eingebettete Logos.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
       "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
KOPFZEILEN = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def ist_api(pfad: str) -> bool:
    return pfad.startswith("/v1/")


def fehlerantwort(pfad: str, code: int, text: str, kopf: dict | None = None) -> JSONResponse:
    """Fehler wie gewohnt als {"detail": ...}; unter /v1 in der Form von OpenAI,
    deren Meldung Clients wie Open WebUI dem Nutzer zeigen."""
    if ist_api(pfad):
        art = "invalid_request_error" if code < 500 else "server_error"
        return JSONResponse({"error": {"message": text, "type": art, "code": code}},
                            status_code=code, headers=kopf)
    return JSONResponse({"detail": text}, status_code=code, headers=kopf)


def koerper_grenze(pfad: str) -> int:
    return MAX_MB * 1024 * 1024 + 64 * 1024 if pfad in ("/api/diarisieren", API_PFAD) else KLEIN


def koerper_abweisen(scope: dict) -> tuple[int, str] | None:
    """Groesse eines POST pruefen, BEVOR er gelesen wird.

    FastAPI parst multipart vollstaendig, ehe der Endpunkt ihn sieht, und legt
    Dateiteile ohne eigene Grenze in /tmp ab — an jedem Endpunkt, der Form()
    nimmt. Deshalb gilt die Grenze fuer jeden POST, nicht nur fuer den Upload.
    Mehr als Content-Length liest uvicorn nie; ohne die Angabe (chunked) ist die
    Groesse vorab unbekannt, das wird abgewiesen — ausser unter /v1: Open WebUI
    streamt die Datei ohne Laengenangabe, dort zaehlt Schutz beim Lesen mit und
    bricht an derselben Grenze ab.
    """
    kopf = dict(scope["headers"])
    laenge = kopf.get(b"content-length")
    pfad = scope["path"]
    if laenge is None and pfad == API_PFAD:
        return None
    if laenge is None or b"transfer-encoding" in kopf:
        return 411, "Content-Length fehlt"
    upload = koerper_grenze(pfad) > KLEIN
    if not laenge.isdigit() or int(laenge) > koerper_grenze(pfad):
        return 413, f"Datei groesser als {MAX_MB} MB" if upload else "Anfrage zu gross"
    return None


def api_abweisen(scope: dict) -> tuple[int, str] | None:
    """Unter /v1 zuerst der Schluessel, vor allem anderen. Ohne konfigurierten
    Schluessel gibt es die Tuer nicht."""
    if API_SCHLUESSEL is None:
        return 404, "Not Found"
    art, _, wert = dict(scope["headers"]).get(b"authorization", b"").partition(b" ")
    if art.lower() != b"bearer" or not secrets.compare_digest(wert.strip(), API_SCHLUESSEL):
        return 401, "Schluessel fehlt oder ist falsch"
    return None


# Plaetze fuer die Arbeit. Die Oberflaeche belegt sie je Anfrage; die
# Maschinen-Schnittstelle belegt fuer die ganze Anfrage einen eigenen und
# wartet im Lauf auf die Plaetze fuer Diarisierung und Text.
PLAETZE = {"diarisieren": asyncio.Semaphore(GLEICHZEITIG),
           "text": asyncio.Semaphore(GLEICHZEITIG_TEXT),
           "api": asyncio.Semaphore(GLEICHZEITIG_API)}
PLATZ_JE_PFAD = {"/api/diarisieren": "diarisieren", "/api/transkript": "text", API_PFAD: "api"}


class Schutz:
    """Vor jeder Anfrage Schluessel (/v1), Groesse und freie Plaetze pruefen,
    an jede Antwort die Sicherheitskopfzeilen haengen.

    Reines ASGI statt @app.middleware: so laesst sich abweisen, bevor ein Byte
    des Koerpers gelesen ist, und der Endpunkt merkt weiterhin, wenn der Browser
    auflegt.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        pfad = scope["path"]

        async def senden(nachricht) -> None:
            if nachricht["type"] == "http.response.start":
                kopf = MutableHeaders(scope=nachricht)
                for k, v in KOPFZEILEN.items():
                    kopf.setdefault(k, v)
                if pfad.startswith("/api/") or ist_api(pfad) or pfad == "/health":
                    kopf["Cache-Control"] = "no-store"
                else:
                    # Seite, Skripte, Thema: jedes Mal kurz nachfragen (ETag,
                    # sonst 304). Ohne das behaelt der Browser nach einem Update
                    # stundenlang das alte Skript.
                    kopf.setdefault("Cache-Control", "no-cache")
            await send(nachricht)

        abweisung = api_abweisen(scope) if ist_api(pfad) else None
        if abweisung is None and scope["method"] != "POST":
            await self.app(scope, receive, senden)
            return
        platz = PLAETZE.get(PLATZ_JE_PFAD.get(pfad, ""))
        if abweisung is None:
            abweisung = koerper_abweisen(scope)
        if abweisung is None and platz is not None and platz.locked():
            abweisung = 503, "Gerade ausgelastet — bitte gleich noch einmal."
        if abweisung:
            kopf = {"WWW-Authenticate": "Bearer"} if abweisung[0] == 401 else None
            antwort = fehlerantwort(pfad, abweisung[0], abweisung[1], kopf)
            await antwort(scope, receive, senden)
            return

        komplett = False
        gelesen = 0
        grenze = koerper_grenze(pfad)

        async def lesen():
            # Waehrend des Uploads: kein Paket binnen KOERPER_PAUSE_S, Abbruch.
            # FastAPI meldet das als 400; der Platz ist danach wieder frei.
            # Mitgezaehlt wird immer, noetig ist es nur ohne Content-Length.
            nonlocal komplett, gelesen
            if komplett:
                return await receive()
            nachricht = await asyncio.wait_for(receive(), KOERPER_PAUSE_S)
            gelesen += len(nachricht.get("body", b""))
            if gelesen > grenze:
                raise HTTPException(413, f"Datei groesser als {MAX_MB} MB")
            if nachricht["type"] != "http.request" or not nachricht.get("more_body"):
                komplett = True
            return nachricht

        if platz is None:
            await self.app(scope, lesen, senden)
            return
        async with platz:
            await self.app(scope, lesen, senden)


app.add_middleware(Schutz)


@app.exception_handler(StarletteHTTPException)
async def http_fehler(anfrage: Request, e: StarletteHTTPException):
    if ist_api(anfrage.url.path):
        return fehlerantwort(anfrage.url.path, e.status_code, str(e.detail), e.headers)
    return await http_exception_handler(anfrage, e)


@app.exception_handler(RequestValidationError)
async def eingabe_fehler(anfrage: Request, e: RequestValidationError):
    if ist_api(anfrage.url.path):
        felder = ", ".join(sorted({str(f["loc"][-1]) for f in e.errors()}))
        return fehlerantwort(anfrage.url.path, 400, f"Eingabe fehlt oder ist falsch: {felder}")
    return await request_validation_exception_handler(anfrage, e)


async def solange_verbunden(anfrage: Request, arbeit):
    """Arbeit abbrechen, sobald der Browser auflegt — sonst laeuft eine
    verlassene Anfrage bis zur Zeitgrenze weiter und haelt Platz und Platte."""
    aufgabe = asyncio.ensure_future(arbeit)
    try:
        while True:
            fertig, _ = await asyncio.wait({aufgabe}, timeout=1.0)
            if fertig:
                return aufgabe.result()
            if await anfrage.is_disconnected():
                raise HTTPException(499, "Browser hat abgebrochen")
    finally:
        aufgabe.cancel()


def pruefe_kennung(kennung: str) -> str:
    if not KENNUNG.fullmatch(kennung or ""):
        raise HTTPException(400, "unzulaessige Kennung")
    return kennung


def ablage_belegt_mb() -> float:
    if not ABLAGE.exists():
        return 0.0
    return sum(f.stat().st_size for f in ABLAGE.iterdir() if f.is_file()) / 1024 / 1024


# Platz, den laufende Uploads schon zugesagt bekommen haben, aber noch nicht
# belegen. Pruefen und Vormerken geschehen ohne await dazwischen, also atomar
# fuer die Ereignisschleife: parallele Uploads kommen nicht gemeinsam an der
# Grenze vorbei.
_vorgemerkt_mb = 0.0


@contextlib.contextmanager
def platz_vormerken(mb: float):
    global _vorgemerkt_mb
    if ablage_belegt_mb() + _vorgemerkt_mb + mb > ABLAGE_MAX_MB:
        raise HTTPException(503, "Gerade zu viele Aufnahmen in Arbeit — bitte gleich noch einmal.")
    _vorgemerkt_mb += mb
    try:
        yield
    finally:
        _vorgemerkt_mb -= mb


def stand() -> str:
    """Version und Commit (sieben Stellen) des Images, fuer die Fusszeile: auf
    einer fremden Maschine die erste Frage, wenn etwas nicht stimmt."""
    version = os.environ.get("TRANSKRIPT_VERSION", "").strip() or "lokal"
    commit = os.environ.get("TRANSKRIPT_COMMIT", "").strip()
    return f"{version} · {commit[:7]}" if commit else version


def thema() -> dict:
    pfad = themenordner() / f"{THEME}.json"
    if not pfad.exists():
        raise RuntimeError(f"Thema {THEME!r} gibt es nicht: {pfad}")
    t = json.loads(pfad.read_text(encoding="utf-8"))
    # Die Fusszeile darf die Aufbewahrung nennen, ohne sie zu kennen — sonst
    # stuende in der Datei eine Zahl, die der Betrieb still veraendert.
    t["fusszeile"] = (t.get("fusszeile") or "").replace(
        "{aufbewahrung}", f"{AUFBEWAHRUNG_H:g}")
    t["stand"] = stand()
    return t


def grund(e: httpx.HTTPError) -> str:
    """Was der Nutzer ueber einen Fehler des Modelldienstes erfaehrt.

    Die Dienste formulieren ihre Auskunft selbst allgemein ("Audio nicht
    lesbar", "Modell fehlt im Modellspeicher"); die reicht die Oberflaeche
    durch. Alles andere — Verbindungsfehler mit internen Adressen, Stacktraces
    eines 500 — steht nur im Protokoll dieses Containers.
    """
    print(f"[dienst] {type(e).__name__}: {e}", file=sys.stderr, flush=True)
    antwort = getattr(e, "response", None)
    if antwort is None:
        return "Modelldienst nicht erreichbar"
    try:
        detail = antwort.json().get("detail")
    except ValueError:
        detail = None
    if isinstance(detail, str) and antwort.status_code in (400, 404, 413, 415, 422, 503):
        return detail[:200]
    return f"Modelldienst meldet HTTP {antwort.status_code}"


def status(e: httpx.HTTPError) -> int:
    """Ein 4xx des Dienstes (etwa 415 fuer ein falsches Format) ist ein Fehler
    der Eingabe und geht als solcher weiter; alles andere ist 502."""
    antwort = getattr(e, "response", None)
    code = antwort.status_code if antwort is not None else 502
    return code if 400 <= code < 500 else 502


@app.get("/health")
async def health() -> dict:
    """Nur der Zustand, ohne Modell- oder Betriebsdetails: ohne Anmeldung kann
    jeder im Netz diese Seite abrufen."""
    dienste = {}
    async with httpx.AsyncClient(timeout=5) as c:
        for name, url in (("diarisierung", DIARISIERUNG), ("asr", ASR)):
            try:
                dienste[name] = (await c.get(f"{url}/health")).json().get("status", "unbekannt")
            except Exception:  # noqa: BLE001 — ein toter Dienst ist eine Info, kein Absturz
                dienste[name] = "nicht erreichbar"
    # Die Oberflaeche ist nur so gesund wie das, woran sie haengt.
    schlecht = [n for n, z in dienste.items() if z != "ok"]
    return {"status": "eingeschraenkt: " + ", ".join(schlecht) if schlecht else "ok",
            "dienste": dienste}


@app.get("/api/thema")
async def api_thema() -> dict:
    return thema()


def wav_dauer(pfad: Path) -> float:
    with wave.open(str(pfad)) as w:
        return w.getnframes() / w.getframerate()


def annehmen(datei: UploadFile, ziel: Path) -> None:
    """Upload auf die Platte, ohne ihn ganz in den Speicher zu lesen."""
    with ziel.open("wb") as f:
        shutil.copyfileobj(datei.file, f, 1 << 20)


async def normalisieren(c: httpx.AsyncClient, eingang: Path, ziel: Path) -> None:
    """Die Aufnahme beim Modelldienst in WAV (16 kHz, mono) umwandeln lassen.

    Aus dieser Fassung schneidet die Oberflaeche spaeter die Fenster fuer die
    ASR. ffmpeg laeuft dabei nur im Modelldienst, nicht in diesem Container,
    der als einziger von aussen erreichbar ist."""
    grenze = int(MAX_DAUER_S * RATE * 2) + 1024 * 1024
    with eingang.open("rb") as f:
        async with c.stream("POST", f"{DIARISIERUNG}/normalisieren",
                            files={"datei": ("aufnahme", f)}) as r:
            if r.is_error:
                await r.aread()
                r.raise_for_status()
            geschrieben = 0
            with ziel.open("wb") as aus:
                async for stueck in r.aiter_bytes(1 << 20):
                    geschrieben += len(stueck)
                    if geschrieben > grenze:
                        raise HTTPException(413, f"Aufnahme laenger als {MAX_DAUER_S / 3600:g} h")
                    aus.write(stueck)


async def diarisieren_arbeit(kennung: str, datei: UploadFile) -> dict:
    eingang, wav = ABLAGE / f"{kennung}.eingang", ABLAGE / f"{kennung}.wav"
    try:
        await run_in_threadpool(annehmen, datei, eingang)
        await datei.close()
        async with httpx.AsyncClient(timeout=1800) as c:
            try:
                await normalisieren(c, eingang, wav)
                eingang.unlink()
                if ablage_belegt_mb() > ABLAGE_MAX_MB:
                    raise HTTPException(503, "Gerade zu viele Aufnahmen in Arbeit — "
                                             "bitte gleich noch einmal.")
                # Fester Name statt des Browser-Dateinamens: der landet sonst als
                # Pfad im Dateisystem des Dienstes ("../../..." oder "/etc/...").
                with wav.open("rb") as f:
                    r = await c.post(f"{DIARISIERUNG}/diarisieren",
                                     files={"datei": ("aufnahme.wav", f)})
                r.raise_for_status()
            except httpx.HTTPError as e:
                raise HTTPException(status(e), f"Diarisierung: {grund(e)}") from e
    except BaseException:
        # Auch bei Abbruch durch den Browser (CancelledError): nichts liegen lassen.
        loeschen(kennung)
        raise
    ergebnis = r.json()
    roh_anzahl = len(ergebnis.get("segmente", []))
    ergebnis["segmente"] = zusammenfuegen(ergebnis.get("segmente", []))
    ergebnis["segmente_vor_zusammenfuegen"] = roh_anzahl
    ergebnis["kennung"] = kennung
    (ABLAGE / f"{kennung}.json").write_text(json.dumps(ergebnis, ensure_ascii=False))
    return ergebnis


@app.post("/api/diarisieren")
async def api_diarisieren(anfrage: Request, datei: UploadFile = File(...)) -> JSONResponse:
    groesse = datei.size or 0
    if groesse > MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"Datei groesser als {MAX_MB} MB")
    if not groesse:
        raise HTTPException(400, "leere Datei")
    # Die Aufnahme bleibt hier (als WAV), bis die Sitzung fertig ist — die
    # Transkription braucht sie Segment fuer Segment.
    ABLAGE.mkdir(parents=True, exist_ok=True)
    kennung = secrets.token_urlsafe(32)
    with platz_vormerken(groesse / 1024 / 1024):
        return JSONResponse(await solange_verbunden(anfrage, diarisieren_arbeit(kennung, datei)))


def kuerzel(sprache: str | None) -> str | None:
    """"de-DE", "de" und "DE" sind dieselbe Sprache."""
    return (sprache or "").split("-")[0].strip().lower() or None


def sprecher_von(kennung: str, start: float, ende: float) -> str | None:
    """Wem gehoert dieses Zeitfenster? Aus der gespeicherten Zeitachse, nach
    groesster Ueberschneidung — die Oberflaeche schickt nur Start und Ende."""
    pfad = ABLAGE / f"{kennung}.json"
    if not pfad.exists():
        return None
    segmente = json.loads(pfad.read_text()).get("segmente", [])
    treffer = max(segmente, default=None,
                  key=lambda s: min(s["ende"], ende) - max(s["start"], start))
    return treffer.get("sprecher") if treffer else None


def abschnitte_von(kennung: str, start: float, ende: float) -> list[tuple[float, float]]:
    """Wo in [start, ende] gesprochen wird, laut gespeicherter Zeitachse. Ohne
    passenden Beitrag (oder ohne Zeitachse) das ganze Fenster."""
    pfad = ABLAGE / f"{kennung}.json"
    if pfad.exists():
        for s in json.loads(pfad.read_text()).get("segmente", []):
            if abs(s["start"] - start) < 1e-3 and abs(s["ende"] - ende) < 1e-3:
                teile = [(max(a, start), min(e, ende)) for a, e in s.get("abschnitte", [])]
                teile = [(a, e) for a, e in teile if e > a]
                if teile:
                    return teile
    return [(start, ende)]


def fenster_wav(pfad: Path, von: float, bis: float) -> bytes:
    """Den Ausschnitt [von, bis] als eigene kleine WAV."""
    with wave.open(str(pfad)) as w:
        rate, n = w.getframerate(), w.getnframes()
        a = min(n, int(von * rate))
        w.setpos(a)
        daten = w.readframes(max(0, min(n, math.ceil(bis * rate)) - a))
        form = w.getparams()
    puffer = io.BytesIO()
    with wave.open(puffer, "wb") as aus:
        aus.setparams(form)
        aus.writeframes(daten)
    return puffer.getvalue()


def leiseste_stelle(pfad: Path, von: float, bis: float) -> float:
    """Die leiseste 50-ms-Stelle in [von, bis] — dort schneiden, nicht im Wort."""
    with wave.open(str(pfad)) as w:
        rate = w.getframerate()
        w.setpos(min(w.getnframes(), int(von * rate)))
        proben = array("h", w.readframes(int((bis - von) * rate)))
    if sys.byteorder == "big":
        proben.byteswap()  # WAV ist little-endian
    schritt = rate // 20
    energie = [sum(x * x for x in proben[i:i + schritt])
               for i in range(0, max(1, len(proben) - schritt), schritt)]
    return von + energie.index(min(energie)) * schritt / rate


def stuecke(pfad: Path, start: float, ende: float) -> list[tuple[float, float]]:
    """Ein langes Fenster in Stuecke bis FENSTER_MAX_S teilen."""
    teile, pos = [], start
    while ende - pos > FENSTER_MAX_S:
        grenze = pos + FENSTER_MAX_S
        schnitt = leiseste_stelle(pfad, grenze - 5.0, grenze)
        teile.append((pos, schnitt))
        pos = schnitt
    teile.append((pos, ende))
    return teile


async def asr(c: httpx.AsyncClient, kennung: str, start: float, ende: float,
              sprache: str) -> dict:
    """Text fuer [start, ende]. Die ASR bekommt nur das Fenster samt Rand und
    die Zeiten relativ dazu; ihr eigener RAND (0,3 s) liegt innerhalb davon."""
    quelle = ABLAGE / f"{kennung}.wav"
    texte, erkannt, rechenzeit = [], None, 0.0
    for von, bis in await run_in_threadpool(stuecke, quelle, start, ende):
        a = max(0.0, von - FENSTER_RAND_S)
        daten = await run_in_threadpool(fenster_wav, quelle, a, bis + FENSTER_RAND_S)
        try:
            r = await c.post(f"{ASR}/transkribieren",
                             files={"datei": ("fenster.wav", daten)},
                             data={"start": von - a, "ende": bis - a, "sprache": sprache})
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise HTTPException(status(e), f"ASR: {grund(e)}") from e
        teil = r.json()
        if teil.get("text"):
            texte.append(teil["text"])
        erkannt = erkannt or teil.get("sprache")
        rechenzeit += teil.get("rechenzeit_s") or 0.0
    return {"text": " ".join(texte), "sprache": erkannt, "rechenzeit_s": round(rechenzeit, 2)}


async def asr_abschnitte(c: httpx.AsyncClient, kennung: str,
                         abschnitte: list[tuple[float, float]], sprache: str) -> dict:
    """Text fuer einen Beitrag aus mehreren Abschnitten, ohne die Stille dazwischen."""
    teile = [await asr(c, kennung, a, e, sprache) for a, e in abschnitte]
    return {"text": " ".join(t["text"] for t in teile if t["text"]),
            "sprache": next((t["sprache"] for t in teile if t["sprache"]), None),
            "rechenzeit_s": round(sum(t["rechenzeit_s"] for t in teile), 2)}


@app.post("/api/transkript")
async def api_transkript(anfrage: Request, kennung: str = Form(...), start: float = Form(...),
                         ende: float = Form(...), sprache: str = Form("de")) -> dict:
    pruefe_kennung(kennung)
    # Zeiten kommen vom Browser und gehen bis zu ffmpeg: nur endliche Werte in
    # der richtigen Reihenfolge, und nur innerhalb der Aufnahme.
    if not (math.isfinite(start) and math.isfinite(ende)) or not 0 <= start <= ende:
        raise HTTPException(422, "ungueltiges Zeitfenster")
    if not SPRACHE.fullmatch(sprache):
        raise HTTPException(422, "unbekannte Sprache")
    wav = ABLAGE / f"{kennung}.wav"
    if not wav.exists():
        raise HTTPException(404, "Aufnahme zu dieser Kennung nicht mehr da")
    if ende > wav_dauer(wav) + 1.0:
        raise HTTPException(422, "Zeitfenster ausserhalb der Aufnahme")
    return await solange_verbunden(anfrage, transkript_arbeit(kennung, start, ende, sprache))


async def transkript_arbeit(kennung: str, start: float, ende: float, sprache: str) -> dict:
    abschnitte = await run_in_threadpool(abschnitte_von, kennung, start, ende)
    async with httpx.AsyncClient(timeout=600) as c:
        if sprache != "auto":
            return await asr_abschnitte(c, kennung, abschnitte, sprache)

        # Gedaechtnis je Aufnahme: welche Sprache zuletzt bei wem erkannt wurde.
        # Liegt neben der Aufnahme und verschwindet mit ihr.
        pfad = ABLAGE / f"{kennung}.sprachen.json"
        zustand = json.loads(pfad.read_text()) if pfad.exists() else {"sprecher": {}, "zuletzt": None}
        sprecher = sprecher_von(kennung, start, ende)
        geerbt = zustand["sprecher"].get(sprecher) or zustand["zuletzt"] or SPRACHE_VORGABE

        erkannt = None
        if sum(e - a for a, e in abschnitte) >= AUTO_MIN_S:
            antwort = await asr_abschnitte(c, kennung, abschnitte, "auto")
            erkannt = kuerzel(antwort.get("sprache"))
            if erkannt and (not SPRACHEN_ERLAUBT or erkannt in SPRACHEN_ERLAUBT):
                zustand["sprecher"][sprecher or "?"] = erkannt
                zustand["zuletzt"] = erkannt
                pfad.write_text(json.dumps(zustand))
                return {**antwort, "sprache": erkannt, "sprache_quelle": "erkannt"}
        antwort = await asr_abschnitte(c, kennung, abschnitte, geerbt)
        aus = {**antwort, "sprache": geerbt, "sprache_quelle": "uebernommen"}
        if erkannt:
            aus["verworfen"] = erkannt
        return aus


def loeschen(kennung: str) -> int:
    weg = 0
    for endung in (".eingang", ".wav", ".json", ".sprachen.json"):
        f = ABLAGE / f"{kennung}{endung}"
        if f.exists():
            f.unlink()
            weg += 1
    return weg


@app.post("/api/aufnahme/loeschen")
async def api_aufnahme_loeschen(kennung: str = Form(...)) -> dict:
    """Die Oberflaeche ruft das, sobald das Protokoll steht — dann liegt die
    Aufnahme nicht bis zum Ablauf der Aufbewahrung herum. POST mit der Kennung
    im Koerper, nicht DELETE mit ihr im Pfad: Pfade landen in Zugriffsprotokollen."""
    return {"geloescht": loeschen(pruefe_kennung(kennung))}


# --- Maschinen-Schnittstelle ---

def einzeilig(text: str | None) -> str:
    return " ".join((text or "").split())


async def gesamt_arbeit(kennung: str, datei: UploadFile, sprache: str) -> dict:
    """Die ganze Aufnahme am Stueck: dieselben Schritte wie die Oberflaeche —
    erst die Zeitachse, dann Beitrag fuer Beitrag der Text —, nur ohne Browser
    dazwischen. Danach ist die Aufnahme weg, auch bei Fehler oder Abbruch."""
    try:
        async with PLAETZE["diarisieren"]:
            ergebnis = await diarisieren_arbeit(kennung, datei)
        for s in ergebnis["segmente"]:
            if not s.get("text"):
                async with PLAETZE["text"]:
                    t = await transkript_arbeit(kennung, s["start"], s["ende"], sprache)
                s["text"], s["sprache"] = t.get("text"), t.get("sprache")
            s["text"] = einzeilig(s.get("text"))
        return ergebnis
    finally:
        loeschen(kennung)


def zeitmarke(s: float, mit_stunden: bool) -> str:
    h, m, sek = int(s // 3600), int(s % 3600 // 60), int(s % 60)
    return f"{h}:{m:02d}:{sek:02d}" if mit_stunden else f"{m + 60 * h:02d}:{sek:02d}"


def untertitelzeit(s: float, trenner: str) -> str:
    ms = round(s * 1000)
    return (f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d}"
            f"{trenner}{ms % 1000:03d}")


def api_antwort(ergebnis: dict, form: str):
    """Text je Beitrag mit Zeit und Sprecher, so benannt wie in der Oberflaeche.
    Mit nur einem Sprecher reiner Text: so bleibt ein Diktat ein Diktat."""
    segmente = ergebnis["segmente"]
    sprecher = sorted({s["sprecher"] for s in segmente})
    if len(sprecher) <= 1:
        text = " ".join(s["text"] for s in segmente if s["text"])
    else:
        lang = (ergebnis.get("dauer_s") or 0) >= 3600
        text = "\n".join(f"[{zeitmarke(s['start'], lang)}] {s['sprecher']}: {s['text']}".rstrip()
                         for s in segmente)
    if form == "json":
        return {"text": text}
    if form == "text":
        return PlainTextResponse(text)
    if form == "verbose_json":
        sprachen = [s["sprache"] for s in segmente if s.get("sprache")]
        return {"task": "transcribe",
                "language": max(set(sprachen), key=sprachen.count) if sprachen else None,
                "duration": ergebnis.get("dauer_s"), "text": text, "speakers": sprecher,
                "segments": [{"id": i, "start": s["start"], "end": s["ende"],
                              "speaker": s["sprecher"], "text": s["text"]}
                             for i, s in enumerate(segmente)]}
    trenner = "," if form == "srt" else "."
    bloecke = [f"{untertitelzeit(s['start'], trenner)} --> {untertitelzeit(s['ende'], trenner)}\n"
               f"{s['sprecher']}: {s['text']}" for s in segmente]
    if form == "srt":
        return PlainTextResponse("\n\n".join(f"{i}\n{b}" for i, b in enumerate(bloecke, 1)) + "\n")
    return PlainTextResponse("WEBVTT\n\n" + "\n\n".join(bloecke) + "\n", media_type="text/vtt")


@app.post(API_PFAD)
async def api_transkription(anfrage: Request, file: UploadFile = File(...),
                            model: str = Form(""), language: str = Form(""),
                            response_format: str = Form("json")):
    """Wie POST /v1/audio/transcriptions bei OpenAI. `model` wird angenommen und
    nicht gebraucht, es gibt nur ein Modell; ohne `language` gilt dieselbe
    Vorgabe wie in der Oberflaeche, "auto" erkennt je Beitrag."""
    del model
    groesse = file.size or 0
    if groesse > MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"Datei groesser als {MAX_MB} MB")
    if not groesse:
        raise HTTPException(400, "leere Datei")
    sprache = kuerzel(language) or SPRACHE_VORGABE
    if not SPRACHE.fullmatch(sprache):
        raise HTTPException(400, "unbekannte Sprache")
    form = (response_format or "json").strip().lower()
    if form not in API_FORMATE:
        raise HTTPException(400, "response_format: " + ", ".join(sorted(API_FORMATE)))
    ABLAGE.mkdir(parents=True, exist_ok=True)
    kennung = secrets.token_urlsafe(32)
    with platz_vormerken(groesse / 1024 / 1024):
        ergebnis = await solange_verbunden(anfrage, gesamt_arbeit(kennung, file, sprache))
    return api_antwort(ergebnis, form)


app.mount("/statisch", StaticFiles(directory=HIER / "statisch"), name="statisch")
# Logos liegen beim Thema, nicht bei der Oberflaeche — sonst muesste man sie
# beim Themenwechsel an zwei Stellen pflegen.
# Logos aus assets/ — oder flach neben der JSON-Datei, denn eine ConfigMap
# kennt keine Unterordner. check_dir=False: eine Wortmarke braucht keinen Ordner.
_assets = themenordner() / "assets"
app.mount("/thema-assets",
          StaticFiles(directory=_assets if _assets.is_dir() else themenordner(), check_dir=False),
          name="thema-assets")


@app.get("/", response_class=HTMLResponse)
async def start() -> HTMLResponse:
    return HTMLResponse((HIER / "statisch" / "index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    thema()  # frueh scheitern, wenn das Thema fehlt
    # Ohne "server: uvicorn" — die Version des Unterbaus verraet niemandem etwas Gutes.
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8030")),
                server_header=False)
