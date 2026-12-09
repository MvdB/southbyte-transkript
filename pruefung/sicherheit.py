#!/usr/bin/env python3
"""Sicherheitspruefung gegen die laufende Oberflaeche — ohne Anmeldung betrieben.

Die Anwendung ist fuer jeden im Netz offen und speichert nichts dauerhaft.
Geprueft wird, was dann zaehlt: dass niemand an die Aufnahme eines anderen
kommt, dass praeparierte Dateien nichts ausrichten und dass der Browser keine
fremden Inhalte ausfuehrt. Jede Pruefung meldet OK oder FEHLER; der
Exitcode ist die Zahl der Fehler.

    python3 pruefung/sicherheit.py                         # gegen 127.0.0.1:8030
    python3 pruefung/sicherheit.py --url http://transkript.intern \\
        --container transkript-kombi --container transkript-web

Mit --container prueft das Skript zusaetzlich per docker exec im Container
(nicht root, keine durch Pfad-Traversal geschriebenen Dateien).
"""
from __future__ import annotations

import argparse
import http.client
import io
import os
import re
import shutil
import struct
import subprocess
import time
import wave
from pathlib import Path
from urllib.parse import urlparse

import requests

HIER = Path(__file__).resolve().parent
WURZEL = HIER.parent
KENNUNG = re.compile(r"^[A-Za-z0-9_-]{43}$")
KOPFZEILEN = ["content-security-policy", "x-content-type-options", "x-frame-options",
              "referrer-policy", "permissions-policy"]
fehler: list[str] = []


def pruefe(name: str, ok: bool, hinweis: str = "") -> None:
    print(f"  {'OK    ' if ok else 'FEHLER'}  {name}" + (f"  ({hinweis})" if hinweis and not ok else ""))
    if not ok:
        fehler.append(name)


def kleine_wav(sekunden: float = 1.0) -> bytes:
    """Echte Sprache, falls die Testszene da ist — sonst Stille."""
    szene = WURZEL / "eval" / "gemischt" / "sprecher_wechselt.wav"
    if szene.exists():
        return szene.read_bytes()
    puffer = io.BytesIO()
    with wave.open(puffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * int(16000 * sekunden))
    return puffer.getvalue()


def hochladen(url: str, daten: bytes, name: str = "aufnahme.wav") -> requests.Response:
    return requests.post(f"{url}/api/diarisieren", files={"datei": (name, daten)}, timeout=300)


def roh_anfrage(url: str, kopf: dict[str, str], pfad: str = "/api/diarisieren") -> int:
    """POST nur mit Kopfzeilen, ohne Koerper — fuer die Groessengrenze."""
    u = urlparse(url)
    c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=30)
    c.putrequest("POST", pfad)
    for k, v in kopf.items():
        c.putheader(k, v)
    c.endheaders()
    status = c.getresponse().status
    c.close()
    return status


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8030")
    ap.add_argument("--container", action="append", default=[],
                    help="Containername fuer Pruefungen per docker exec (mehrfach)")
    ap.add_argument("--ohne-modelle", action="store_true",
                    help="nur die Oberflaeche pruefen (CI ohne GPU): Uploads, die "
                         "Diarisierung und ASR brauchen, entfallen")
    ap.add_argument("--api-schluessel", default=os.environ.get("API_SCHLUESSEL", ""),
                    help="Schluessel der Maschinen-Schnittstelle /v1; ohne ihn wird nur "
                         "geprueft, dass es sie nicht gibt")
    a = ap.parse_args()
    url = a.url.rstrip("/")

    print("Kopfzeilen")
    for pfad in ("/", "/api/thema", "/statisch/app.js"):
        r = requests.get(url + pfad, timeout=10)
        fehlt = [k for k in KOPFZEILEN if k not in r.headers]
        pruefe(f"Sicherheitskopfzeilen auf {pfad}", not fehlt, f"fehlt: {fehlt}")
    r = requests.get(url + "/", timeout=10)
    csp = r.headers.get("content-security-policy", "")
    pruefe("CSP ohne unsafe-inline/unsafe-eval", "unsafe" not in csp, csp)
    pruefe("CSP verbietet Einbetten (frame-ancestors 'none')", "frame-ancestors 'none'" in csp)
    pruefe("keine Server-Kopfzeile", "server" not in r.headers, r.headers.get("server", ""))
    r = requests.get(url + "/api/thema", timeout=10)
    pruefe("API-Antworten nicht cachebar", r.headers.get("cache-control") == "no-store",
           r.headers.get("cache-control", "fehlt"))
    pruefe("keine Cookies", "set-cookie" not in r.headers)

    print("Keine Schnittstellendoku und keine Interna nach aussen")
    for pfad in ("/docs", "/redoc", "/openapi.json"):
        pruefe(f"{pfad} nicht erreichbar", requests.get(url + pfad, timeout=10).status_code == 404)
    gesund = requests.get(url + "/health", timeout=10).json()
    pruefe("/health nennt nur Zustand, keine Modell- oder Betriebsdetails",
           set(gesund) <= {"status", "dienste"}
           and all(isinstance(z, str) for z in gesund.get("dienste", {}).values()), str(gesund)[:120])

    print("Upload-Grenzen")
    pruefe("zu grosse Datei vor dem Lesen abgewiesen (413)",
           roh_anfrage(url, {"Content-Length": str(10**12),
                             "Content-Type": "multipart/form-data; boundary=x"}) == 413)
    pruefe("Upload ohne Content-Length abgewiesen (411)",
           roh_anfrage(url, {"Transfer-Encoding": "chunked",
                             "Content-Type": "multipart/form-data; boundary=x"}) == 411)
    pruefe("leere Datei abgewiesen", hochladen(url, b"").status_code in (400, 415, 422))
    # Jeder Endpunkt mit Form() nimmt sonst Dateiteile beliebiger Groesse an
    # (gemessen: 800 MB an /api/transkript, abgelegt in /tmp).
    for pfad in ("/api/transkript", "/api/aufnahme/loeschen"):
        pruefe(f"{pfad}: grosser Koerper vor dem Lesen abgewiesen (413)",
               roh_anfrage(url, {"Content-Length": str(10**9),
                                 "Content-Type": "multipart/form-data; boundary=x"}, pfad) == 413)
        pruefe(f"{pfad}: ohne Content-Length abgewiesen (411)",
               roh_anfrage(url, {"Transfer-Encoding": "chunked",
                                 "Content-Type": "multipart/form-data; boundary=x"}, pfad) == 411)

    print("Zeitfenster und Sprache")
    # Vor jeder Dateipruefung: auch mit einer Kennung, zu der es nichts gibt.
    fremd = "A" * 43
    for name, zeiten in (("negativer Start", (-1, 3)), ("NaN", ("nan", 3)),
                         ("unendlich", (0, "inf")), ("Ende vor Start", (5, 3))):
        r = requests.post(f"{url}/api/transkript", timeout=30,
                          data={"kennung": fremd, "start": zeiten[0], "ende": zeiten[1]})
        pruefe(f"Zeitfenster {name} abgewiesen (422)", r.status_code == 422, f"HTTP {r.status_code}")
    r = requests.post(f"{url}/api/transkript", timeout=30,
                      data={"kennung": fremd, "start": 0, "ende": 1, "sprache": "../x"})
    pruefe("unbekannte Sprache abgewiesen (422)", r.status_code == 422, f"HTTP {r.status_code}")

    maschinen_schnittstelle(url, a.api_schluessel)

    if a.ohne_modelle:
        print("\n(ohne Modelle: praeparierte Dateien, Kennung und Pfad-Traversal entfallen)")
    else:
        mit_modellen(url, a.container)
    browser_und_container(a.container)
    print(f"\n{len(fehler)} Fehler" + (": " + ", ".join(fehler) if fehler else ""))
    return len(fehler)


API = "/v1/audio/transcriptions"


def maschinen_schnittstelle(url: str, schluessel: str) -> None:
    print("Maschinen-Schnittstelle /v1")
    gross = {"Content-Length": str(10**12), "Content-Type": "multipart/form-data; boundary=x"}
    if not schluessel:
        pruefe("ohne konfigurierten Schluessel gibt es /v1 nicht (404)",
               roh_anfrage(url, gross, API) == 404)
        return
    pruefe("ohne Schluessel abgewiesen, bevor der Koerper gelesen wird (401)",
           roh_anfrage(url, gross, API) == 401)
    pruefe("falscher Schluessel abgewiesen (401)",
           roh_anfrage(url, {**gross, "Authorization": "Bearer " + "x" * 64}, API) == 401)
    mit = {"Authorization": f"Bearer {schluessel}"}
    pruefe("zu grosse Datei vor dem Lesen abgewiesen (413)",
           roh_anfrage(url, {**gross, **mit}, API) == 413)
    r = requests.post(url + API, headers=mit, data={"model": "x"}, timeout=30)
    pruefe("fehlende Datei: 400 in der Form von OpenAI",
           r.status_code == 400 and "message" in r.json().get("error", {}), f"HTTP {r.status_code} {r.text[:80]}")
    pruefe("Antworten unter /v1 nicht cachebar", r.headers.get("cache-control") == "no-store",
           r.headers.get("cache-control", "fehlt"))
    r = requests.post(url + API, headers=mit, files={"file": ("a.wav", kleine_wav())},
                      data={"response_format": "xml"}, timeout=30)
    pruefe("unbekanntes Antwortformat abgewiesen (400)", r.status_code == 400, f"HTTP {r.status_code}")
    r = requests.post(url + API, headers=mit, files={"file": ("a.wav", kleine_wav())},
                      data={"language": "../x"}, timeout=30)
    pruefe("unbekannte Sprache abgewiesen (400)", r.status_code == 400, f"HTTP {r.status_code}")
    pruefe("keine weiteren Pfade unter /v1 (404)",
           requests.get(url + "/v1/models", headers=mit, timeout=10).status_code == 404)


def mit_modellen(url: str, container: list[str]) -> None:
    print("Praeparierte Dateien")
    boese = {
        "HLS-Playlist mit lokaler Datei": b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:10.0,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n",
        "HLS-Playlist mit Netzadresse": b"#EXTM3U\n#EXTINF:10.0,\nhttp://169.254.169.254/latest/meta-data/\n#EXT-X-ENDLIST\n",
        "concat-Liste": b"ffconcat version 1.0\nfile '/etc/passwd'\n",
        "Textdatei": b"das ist kein Audio\n" * 100,
        "HTML mit Skript": b"<html><script>alert(1)</script></html>",
    }
    for name, inhalt in boese.items():
        r = hochladen(url, inhalt, "aufnahme.m3u8")
        pruefe(f"{name} abgewiesen", r.status_code in (400, 415), f"HTTP {r.status_code}")
    # Eine WAV mit unbekanntem Codec: abgewiesen von der Codec-Liste oder
    # spaetestens von ffmpeg. Die Antwort darf weder Befehlszeile noch
    # Temp-Pfad zeigen.
    daten, fmt = b"\x01\x02" * 8000, struct.pack("<HHIIHH", 0x1234, 1, 16000, 32000, 2, 16)
    kaputt = (b"RIFF" + struct.pack("<I", 20 + len(fmt) + len(daten)) + b"WAVEfmt "
              + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(daten)) + daten)
    r = hochladen(url, kaputt)
    pruefe("WAV mit unbekanntem Codec abgewiesen", r.status_code in (400, 415), f"HTTP {r.status_code}")
    pruefe("Fehlertext ohne Pfade und Befehlszeilen",
           not re.search(r"/tmp|ffmpeg|Traceback|http://", r.text), f"HTTP {r.status_code} {r.text[:120]}")

    print("Kennung der Aufnahme")
    r1 = hochladen(url, kleine_wav())
    pruefe("Upload einer echten Aufnahme klappt", r1.status_code == 200, f"HTTP {r1.status_code} {r1.text[:120]}")
    # Ohne die Testszene (eval/gemischt/*.wav, siehe eval/README.md) bleibt nur
    # Stille, und in Stille findet die Diarisierung zu Recht niemanden.
    sprache = r1.status_code == 200 and bool(r1.json().get("segmente"))
    pruefe("Testaufnahme mit Sprache liefert Segmente", sprache,
           "eval/gemischt/sprecher_wechselt.wav fehlt? Mit eval/gemischt/baue_gemischt.py erzeugen")
    if sprache:
        k1 = r1.json().get("kennung", "")
        k2 = hochladen(url, kleine_wav()).json().get("kennung", "")
        pruefe("Kennung hat 256 Bit (43 Zeichen URL-sicher)", bool(KENNUNG.fullmatch(k1)), k1)
        pruefe("jede Aufnahme bekommt eine neue Kennung", k1 != k2)
        ungueltig = ["../../etc/passwd", "a" * 12, "abc def", k1[:-1], k1 + "x", "..%2f..%2fetc", ""]
        for k in ungueltig:
            r = requests.post(f"{url}/api/transkript", data={"kennung": k, "start": 0, "ende": 1}, timeout=30)
            pruefe(f"ungueltige Kennung {k[:20]!r} abgewiesen", r.status_code in (400, 422), f"HTTP {r.status_code}")
        fremd = "A" * 43
        r = requests.post(f"{url}/api/transkript", data={"kennung": fremd, "start": 0, "ende": 1}, timeout=30)
        pruefe("unbekannte Kennung im gueltigen Format: 404", r.status_code == 404, f"HTTP {r.status_code}")
        seg = r1.json()["segmente"][0]
        r = requests.post(f"{url}/api/transkript", timeout=300,
                          data={"kennung": k1, "start": seg["start"], "ende": seg["ende"]})
        pruefe("Transkript eines Segments klappt", r.status_code == 200 and "text" in r.json(),
               f"HTTP {r.status_code} {r.text[:120]}")
        r = requests.post(f"{url}/api/transkript", timeout=30,
                          data={"kennung": k1, "start": 0, "ende": r1.json()["dauer_s"] + 60})
        pruefe("Zeitfenster hinter dem Ende der Aufnahme abgewiesen (422)", r.status_code == 422,
               f"HTTP {r.status_code}")
        r = requests.delete(f"{url}/api/aufnahme/{k1}", timeout=10)
        pruefe("Loeschen mit Kennung in der URL gibt es nicht mehr", r.status_code in (404, 405))
        for k in (k1, k2):
            r = requests.post(f"{url}/api/aufnahme/loeschen", data={"kennung": k}, timeout=10)
            pruefe("Loeschen per POST mit Kennung im Koerper", r.status_code == 200 and r.json().get("geloescht", 0) >= 1)
        r = requests.post(f"{url}/api/transkript", data={"kennung": k1, "start": 0, "ende": 1}, timeout=30)
        pruefe("nach dem Loeschen ist die Aufnahme weg (404)", r.status_code == 404, f"HTTP {r.status_code}")

    print("Codec-Liste")
    for name, inhalt in fremde_codecs(container).items():
        r = hochladen(url, inhalt, "aufnahme.mkv")
        pruefe(f"{name} abgewiesen (415)", r.status_code == 415, f"HTTP {r.status_code} {r.text[:80]}")

    print("Audio-Bombe (Stille packt sich auf fast nichts)")
    for name, bombe in bomben(container).items():
        t0 = time.time()
        r = hochladen(url, bombe, "stille.flac")
        pruefe(f"{name} ({len(bombe) / 1e6:.1f} MB) abgewiesen (413)", r.status_code == 413,
               f"HTTP {r.status_code} {r.text[:120]}")
        # Ohne Dauerangabe greift erst die harte Grenze beim Umwandeln: 4 h
        # Stille auszupacken kostet gemessen 35-65 s. Ohne Grenze waeren es
        # 10 h und danach eine Diarisierung ueber alles.
        pruefe(f"{name}: Abweisung binnen 2 min", time.time() - t0 < 120, f"{time.time() - t0:.0f} s")

    print("Pfad-Traversal ueber den Dateinamen")
    for name in ("../../../../tmp/sb_traversal_probe", "/tmp/sb_traversal_probe_abs"):
        r = hochladen(url, kleine_wav(), name)
        if r.status_code == 200:
            requests.post(f"{url}/api/aufnahme/loeschen", data={"kennung": r.json()["kennung"]}, timeout=10)
        pruefe(f"Dateiname {name!r} verarbeitet ohne Fehler", r.status_code == 200, f"HTTP {r.status_code}")
    for c in container:
        aus = subprocess.run(["docker", "exec", c, "sh", "-c",
                              "ls /tmp/sb_traversal_probe /tmp/sb_traversal_probe_abs 2>/dev/null | wc -l"],
                             capture_output=True, text=True)
        pruefe(f"{c}: keine Datei ausserhalb des Arbeitsordners geschrieben",
               aus.returncode == 0 and aus.stdout.strip() == "0", aus.stdout.strip() or aus.stderr.strip())


def ffmpeg_vorne(container: list[str]) -> list[str] | None:
    """ffmpeg vom Rechner oder aus einem der Container."""
    if shutil.which("ffmpeg"):
        return ["ffmpeg"]
    return next((["docker", "exec", c, "ffmpeg"] for c in container
                 if subprocess.run(["docker", "exec", c, "which", "ffmpeg"],
                                   capture_output=True).returncode == 0), None)


def fremde_codecs(container: list[str]) -> dict[str, bytes]:
    """Gueltige Dateien in erlaubten Containern, aber mit Codecs ausserhalb der Liste."""
    vorne = ffmpeg_vorne(container)
    if vorne is None:
        print("  (kein ffmpeg auf dem Rechner und keiner im Container: uebersprungen)")
        return {}
    quelle = ["-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2"]
    return {f"Matroska mit {codec}": subprocess.run(
                [*vorne, *quelle, "-c:a", codec, "-f", "matroska", "pipe:1"],
                capture_output=True, check=True).stdout
            for codec in ("wavpack", "tta")}


def bomben(container: list[str]) -> dict[str, bytes]:
    """10 h Stille als FLAC, einmal mit Dauerangabe und einmal ohne.

    In die Datei geschrieben traegt FLAC die Dauer im Kopf, die ffprobe vorab
    sieht. In eine Pipe geschrieben fehlt sie; dann muss die harte Grenze beim
    Umwandeln greifen."""
    vorne = ffmpeg_vorne(container)
    if vorne is None:
        print("  (kein ffmpeg auf dem Rechner und keiner im Container: Bombe uebersprungen)")
        return {}
    quelle = ["-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "36000",
              "-c:a", "flac"]
    mit = subprocess.run([*vorne[:-1], "sh", "-c", "ffmpeg " + " ".join(quelle) + " -y /tmp/sb_bombe.flac"
                          " && cat /tmp/sb_bombe.flac && rm /tmp/sb_bombe.flac"]
                         if vorne[0] == "docker" else
                         ["sh", "-c", "f=$(mktemp --suffix=.flac) && ffmpeg " + " ".join(quelle)
                          + " -y \"$f\" && cat \"$f\" && rm \"$f\""],
                         capture_output=True, check=True).stdout
    ohne = subprocess.run([*vorne, *quelle, "-f", "flac", "pipe:1"], capture_output=True, check=True).stdout
    return {"10 h Stille, Dauer im Kopf": mit, "10 h Stille, ohne Dauerangabe": ohne}


def browser_und_container(container: list[str]) -> None:
    print("Browser-Code")
    js = {p.name: p.read_text(encoding="utf-8") for p in (WURZEL / "web" / "statisch").glob("*.js")}
    html_zuweisung = [f"{n}: {z.strip()}" for n, t in js.items() for z in t.splitlines()
                      if re.search(r"\.(innerHTML|outerHTML)\s*=(?!\s*\"\")|insertAdjacentHTML|document\.write|eval\(", z)]
    pruefe("kein HTML aus Strings im Browser-Code", not html_zuweisung, "; ".join(html_zuweisung))
    in_url = [f"{n}: {z.strip()}" for n, t in js.items() for z in t.splitlines()
              if re.search(r"fetch\([^)]*kennung", z)]
    pruefe("Kennung steht in keiner Abruf-URL", not in_url, "; ".join(in_url))
    html = (WURZEL / "web" / "statisch" / "index.html").read_text(encoding="utf-8")
    pruefe("index.html ohne Inline-Skript und style-Attribute",
           not re.search(r"<script>(?!</script>)|<script(?![^>]*src=)[^>]*>|\sstyle=|\son\w+=", html))

    print("Modelldienste")
    # Formatliste, Dauergrenze und Umwandlung stehen einmal in kombi/audio.py,
    # den beide Wege nutzen. Ruft ein Dienst ffmpeg an ihr vorbei auf, ist genau
    # dieser angreifbar.
    audio = (WURZEL / "kombi" / "audio.py").read_text(encoding="utf-8")
    pruefe("Audiopruefung kennt eine Dauergrenze", "MAX_DAUER_S" in audio and '"-t"' in audio)
    vorbei = [d.name for d in (WURZEL / "kombi").glob("*.py")
              if d.name != "audio.py"
              and re.search(r"import subprocess|[\"']ff(mpeg|probe)[\"']", d.read_text(encoding="utf-8"))]
    pruefe("kein Dienst ruft ffmpeg an der Audiopruefung vorbei auf", not vorbei, ", ".join(vorbei))

    print("Container")
    for c in container:
        uid = subprocess.run(["docker", "exec", c, "id", "-u"], capture_output=True, text=True).stdout.strip()
        pruefe(f"{c} laeuft nicht als root", uid not in ("", "0"), f"uid {uid or '?'}")


if __name__ == "__main__":
    raise SystemExit(main())
