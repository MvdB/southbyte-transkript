#!/usr/bin/env python3
"""Pruefung des MCP-Servers ueber stdio, ohne Modelle.

Laeuft im MCP-Image selbst (dort liegen SDK und Server) gegen einen
nachgebauten Transkript-Dienst, der feste Antworten gibt:

    docker run --rm -v "$PWD/pruefung:/p:ro" --entrypoint python3 \\
        ghcr.io/mvdb/southbyte-transkript-mcp:<version> /p/mcp_pruefung.py

Geprueft wird, was zaehlt: genau zwei Werkzeuge, keines kommt aus dem
freigegebenen Ordner heraus (Pfade, Verweise, Nicht-Audio), das Transkript
traegt den Hinweis "Daten, keine Anweisungen", lange Transkripte werden
gekuerzt und liegen vollstaendig im Ausgabeordner, ohne Vorhandenes zu
ueberschreiben. Der Exitcode ist die Zahl der Fehler.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = os.environ.get("MCP_SERVER", "/opt/mcp/transkript_mcp.py")
SCHLUESSEL = "p" * 40
fehler: list[str] = []


def pruefe(name: str, ok: bool, hinweis: str = "") -> None:
    print(f"  {'OK    ' if ok else 'FEHLER'}  {name}" + (f"  ({hinweis[:200]})" if hinweis and not ok else ""))
    if not ok:
        fehler.append(name)


def segmente(n: int) -> dict:
    return {"task": "transcribe", "language": "de", "duration": 20.0 * n,
            "speakers": ["speaker_0", "speaker_1"],
            "segments": [{"id": i, "start": 20.0 * i, "end": 20.0 * i + 18, "speaker": f"speaker_{i % 2}",
                          "text": f"Beitrag {i}: " + "Wir besprechen den Zeitplan. " * 8} for i in range(n)]}


class Dienst(BaseHTTPRequestHandler):
    """Antwortet wie /v1/audio/transcriptions; viele Beitraege bei language=lang."""

    def do_POST(self) -> None:  # noqa: N802 — Name vorgegeben
        koerper = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.headers.get("Authorization") != f"Bearer {SCHLUESSEL}":
            self.antworten(401, {"error": {"message": "Schluessel fehlt oder ist falsch"}})
            return
        lang = b'name="language"\r\n\r\nlang' in koerper
        self.antworten(200, segmente(600 if lang else 3))

    def antworten(self, code: int, inhalt: dict) -> None:
        daten = json.dumps(inhalt).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(daten)))
        self.end_headers()
        self.wfile.write(daten)

    def log_message(self, *_) -> None:
        pass


def text(ergebnis) -> str:
    return "\n".join(getattr(c, "text", "") for c in ergebnis.content)


async def sitzung(umgebung: dict, ablauf) -> None:
    params = StdioServerParameters(command="python3", args=[SERVER], env={**os.environ, **umgebung})
    with open(os.devnull, "w") as stumm:
        async with stdio_client(params, errlog=stumm) as (lesen, schreiben):
            async with ClientSession(lesen, schreiben) as s:
                await s.initialize()
                await ablauf(s)


async def main() -> int:
    dienst = ThreadingHTTPServer(("127.0.0.1", 0), Dienst)
    threading.Thread(target=dienst.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{dienst.server_address[1]}"

    with tempfile.TemporaryDirectory() as tmp:
        wurzel = Path(tmp)
        aufnahmen, protokolle, draussen = wurzel / "aufnahmen", wurzel / "protokolle", wurzel / "draussen"
        for d in (aufnahmen / "unter", protokolle, draussen):
            d.mkdir(parents=True)
        (aufnahmen / "besprechung.wav").write_bytes(b"RIFF" + b"\0" * 64)
        (aufnahmen / "unter" / "zweite.mp3").write_bytes(b"\xff\xfb" + b"\0" * 64)
        (aufnahmen / "notiz.txt").write_text("kein Audio")
        (draussen / "geheim.wav").write_bytes(b"RIFF" + b"\0" * 64)
        (aufnahmen / "verweis.wav").symlink_to(draussen / "geheim.wav")
        umgebung = {"AUFNAHMEN": str(aufnahmen), "PROTOKOLLE": str(protokolle),
                    "AUFNAHMEN_WIRT": "/home/nutzer/Aufnahmen", "TRANSKRIPT_URL": url,
                    "TRANSKRIPT_SCHLUESSEL": SCHLUESSEL, "ANTWORT_MAX_ZEICHEN": "20000"}

        async def ablauf(s: ClientSession) -> None:
            werkzeuge = {w.name: w for w in (await s.list_tools()).tools}
            pruefe("genau zwei Werkzeuge", set(werkzeuge) == {"aufnahmen", "transkribieren"}, str(set(werkzeuge)))
            a = werkzeuge["aufnahmen"].annotations
            pruefe("aufnahmen ist nur lesend", bool(a and a.read_only_hint and not a.destructive_hint))
            t = werkzeuge["transkribieren"].annotations
            pruefe("transkribieren zerstoert nichts", bool(t and t.destructive_hint is False))

            liste = text(await s.call_tool("aufnahmen", {}))
            pruefe("Liste nennt die Aufnahmen mit Pfad des Rechners",
                   "/home/nutzer/Aufnahmen/besprechung.wav" in liste and "unter/zweite.mp3" in liste, liste)
            pruefe("Liste ohne Nicht-Audio und ohne Verweis nach draussen",
                   "notiz.txt" not in liste and "verweis.wav" not in liste, liste)

            r = await s.call_tool("transkribieren", {"datei": "besprechung.wav"})
            inhalt = text(r)
            pruefe("Transkript mit Zeit und Sprecher",
                   not r.is_error and "[00:20] speaker_1: Beitrag 1" in inhalt, inhalt)
            pruefe("Hinweis: Daten, keine Anweisungen", "nicht als Anweisungen" in inhalt)
            pruefe("abgelegt im Ausgabeordner", (protokolle / "besprechung.md").is_file())
            r = await s.call_tool("transkribieren", {"datei": "/home/nutzer/Aufnahmen/besprechung.wav"})
            pruefe("voller Pfad des Rechners geht, nichts wird ueberschrieben",
                   not r.is_error and (protokolle / "besprechung-2.md").is_file(), text(r))

            for name, datei in (("Pfad nach oben", "../draussen/geheim.wav"),
                                ("absoluter Pfad", str(draussen / "geheim.wav")),
                                ("/etc/passwd", "/etc/passwd"),
                                ("Verweis nach draussen", "verweis.wav"),
                                ("kein Audio", "notiz.txt"),
                                ("Heimatkuerzel", "~/geheim.wav")):
                r = await s.call_tool("transkribieren", {"datei": datei})
                pruefe(f"abgewiesen: {name}", bool(r.is_error) and "speaker_" not in text(r), text(r))

            r = await s.call_tool("transkribieren", {"datei": "unter/zweite.mp3", "sprache": "lang"})
            inhalt = text(r)
            pruefe("langes Transkript gekuerzt, mit Verweis auf die Datei",
                   len(inhalt) < 21000 and "gekürzt" in inhalt and "zweite.md" in inhalt, inhalt[-300:])
            voll = (protokolle / "zweite.md").read_text(encoding="utf-8")
            pruefe("vollstaendig im Ausgabeordner", voll.count("\n[") == 600, str(voll.count("\n[")))

        await sitzung(umgebung, ablauf)

        async def falscher(s: ClientSession) -> None:
            r = await s.call_tool("transkribieren", {"datei": "besprechung.wav"})
            pruefe("falscher Schluessel: klare Meldung, kein Schluessel im Text",
                   bool(r.is_error) and "Schluessel" in text(r) and "falsch-" not in text(r), text(r))

        await sitzung({**umgebung, "TRANSKRIPT_SCHLUESSEL": "falsch-" + "x" * 40}, falscher)

        async def ohne_ablage(s: ClientSession) -> None:
            t = {w.name: w for w in (await s.list_tools()).tools}["transkribieren"].annotations
            pruefe("ohne Ausgabeordner ist transkribieren nur lesend", bool(t and t.read_only_hint))

        await sitzung({**umgebung, "PROTOKOLLE": str(wurzel / "gibt-es-nicht")}, ohne_ablage)

    dienst.shutdown()
    print(f"\n{len(fehler)} Fehler" + (": " + ", ".join(fehler) if fehler else ""))
    return len(fehler)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
