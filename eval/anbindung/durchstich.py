#!/usr/bin/env python3
"""Durchstich: Open WebUI schickt Audio an southbyte-transkript, wie im Betrieb.

Gegen den Teststapel in compose.yaml (dieser Ordner). Ohne Chatmodell: Geprueft
wird, was Open WebUI aus einer angehaengten Aufnahme macht — der Inhalt, den
das Modell im Chat zu sehen bekommt — und was beim Diktat zurueckkommt.

    python3 durchstich.py --audio besprechung.wav --diktat diktat.wav [--lang folge.mp3]

Erwartet: die angehaengte Aufnahme steht mit Zeit und mehreren Sprechern im
Dateiinhalt; das Diktat kommt als reiner Text ohne Sprechermarke; eine lange
Aufnahme (ueber 20 MB) geht in EINER Anfrage an den Dienst, nicht zerlegt.
Der Exitcode ist die Zahl der Fehler.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

fehler: list[str] = []


def pruefe(name: str, ok: bool, hinweis: str = "") -> None:
    print(f"  {'OK    ' if ok else 'FEHLER'}  {name}" + (f"  ({hinweis[:200]})" if hinweis and not ok else ""))
    if not ok:
        fehler.append(name)


def anmelden(url: str, email: str, passwort: str) -> dict:
    r = requests.post(f"{url}/api/v1/auths/signin", json={"email": email, "password": passwort}, timeout=30)
    if r.status_code != 200:
        r = requests.post(f"{url}/api/v1/auths/signup", timeout=30,
                          json={"name": "Durchstich", "email": email, "password": passwort})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def anhaengen(url: str, kopf: dict, pfad: Path) -> tuple[str, float]:
    """Wie eine Datei im Chat: hochladen und verarbeiten lassen."""
    typ = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4"}.get(pfad.suffix.lower(), "audio/wav")
    t0 = time.time()
    with pfad.open("rb") as f:
        r = requests.post(f"{url}/api/v1/files/?process=true&process_in_background=false", headers=kopf,
                          files={"file": (pfad.name, f, typ)}, timeout=3600)
    r.raise_for_status()
    datei = requests.get(f"{url}/api/v1/files/{r.json()['id']}", headers=kopf, timeout=30).json()
    return (datei.get("data") or {}).get("content", ""), time.time() - t0


def anfragen_seit(container: str, seit: str) -> int:
    log = subprocess.run(["docker", "logs", "--since", seit, container], capture_output=True, text=True)
    return len(re.findall(r'"POST /v1/audio/transcriptions HTTP', log.stdout + log.stderr))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8050", help="Open WebUI")
    ap.add_argument("--audio", type=Path, required=True, help="Aufnahme mit mehreren Sprechern")
    ap.add_argument("--diktat", type=Path, required=True, help="kurze Aufnahme mit einem Sprecher")
    ap.add_argument("--lang", type=Path, help="lange Aufnahme ueber 20 MB (optional)")
    ap.add_argument("--container", default="transkript-web", help="Container der Oberflaeche")
    ap.add_argument("--email", default="durchstich@test.local")
    ap.add_argument("--passwort", default="Durchstich-Passwort-1")
    a = ap.parse_args()
    url = a.url.rstrip("/")
    kopf = anmelden(url, a.email, a.passwort)
    version = requests.get(f"{url}/api/version", timeout=10).json().get("version")
    print(f"Open WebUI {version}")

    inhalt, dauer = anhaengen(url, kopf, a.audio)
    sprecher = set(re.findall(r"^\[\d+:\d\d\] (speaker_\d+):", inhalt, re.M))
    pruefe(f"angehaengte Aufnahme: Transkript mit Zeit und {len(sprecher)} Sprechern ({dauer:.1f} s)",
           len(sprecher) >= 2, inhalt[:200])

    with a.diktat.open("rb") as f:
        r = requests.post(f"{url}/api/v1/audio/transcriptions", headers=kopf, timeout=600,
                          files={"file": (a.diktat.name, f, "audio/wav")})
    text = r.json().get("text", "") if r.ok else r.text
    pruefe("Diktat: reiner Text ohne Sprechermarke", r.ok and text and "speaker_" not in text, text)

    if a.lang:
        seit = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        inhalt, dauer = anhaengen(url, kopf, a.lang)
        zeilen = len(re.findall(r"^\[\d+:\d\d(?::\d\d)?\] speaker_\d+:", inhalt, re.M))
        n = anfragen_seit(a.container, seit)
        pruefe(f"lange Aufnahme ({a.lang.stat().st_size / 1e6:.1f} MB): {zeilen} Beitraege in "
               f"{dauer:.0f} s", zeilen >= 10, inhalt[:200])
        pruefe("lange Aufnahme in einer Anfrage, nicht zerlegt", n == 1, f"{n} Anfragen")

    print(f"\n{len(fehler)} Fehler" + (": " + ", ".join(fehler) if fehler else ""))
    return len(fehler)


if __name__ == "__main__":
    raise SystemExit(main())
