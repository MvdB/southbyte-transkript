#!/usr/bin/env python3
"""Baut gemischtsprachige Testszenen (Deutsch/Englisch) fuer die Spracherkennung.

Gegenstueck zu southbyte-tts/eval/diarisierung/baue_testaudio.py, dessen
Bausteine hier wiederverwendet werden: dieselben vier Qwen3-TTS-Stimmen,
dieselben Pausen, dieselbe RTTM-Wahrheit. Neu ist nur die Sprache je Beitrag.

Zwei Szenen, zwei typische Faelle in Besprechungen:
  sprecher_je_sprache   jeder spricht seine Sprache; dazu kurze Beitraege
                        ("Okay.", "Yes."), an denen die Erkennung allein raet
  sprecher_wechselt     dieselbe Person wechselt mitten drin ins Englische

Synthetisch und sauber — eine Untergrenze des Fehlers, keine Feldmessung.

    (cd ../../../southbyte-tts/serving && ./run_qwen3tts.sh)
    python3 eval/gemischt/baue_gemischt.py
"""
from __future__ import annotations

import io
import json
import sys
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parents[2] / "southbyte-tts" / "eval" / "diarisierung"))
import baue_testaudio as bt  # noqa: E402

SZENEN = {
    "sprecher_je_sprache": [
        ("A", "de", "Guten Morgen zusammen, wir haben heute Besuch aus dem Londoner Team."),
        ("B", "en", "Good morning everyone, thanks for having me. I will keep it short."),
        ("A", "de", "Sehr gerne. Fangen Sie einfach mit dem aktuellen Stand an."),
        ("B", "en", "The migration is almost done, we only have two systems left."),
        ("C", "de", "Welche beiden Systeme sind das genau?"),
        ("B", "en", "Billing and the old reporting server."),
        ("C", "de", "Okay."),
        ("B", "en", "Yes."),
        ("A", "de", "Dann halten wir fest: Abschluss bis Ende des Monats."),
    ],
    "sprecher_wechselt": [
        ("A", "de", "Ich fasse kurz zusammen, was wir letzte Woche beschlossen haben."),
        ("B", "de", "Gut, und danach machen wir die Runde mit den Kollegen aus Dublin."),
        ("A", "en", "For our colleagues from Dublin: the rollout starts next Monday."),
        ("D", "en", "Thank you, that works for us. Do you need anything from our side?"),
        ("A", "en", "Just the test results by Friday, please."),
        ("D", "en", "Sure."),
        ("B", "de", "Danke. Dann machen wir hier Schluss."),
    ],
}
SPRACHNAME = {"de": "german", "en": "english"}


def main() -> int:
    tts = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8002"
    wahrheit = {}
    for name, turns in SZENEN.items():
        sprache_von = {text: spr for _, spr, text in turns}

        def sprich(url, text, stimme, _s=sprache_von):
            """Wie bt.sprich, aber in der Sprache dieses Beitrags statt fest Deutsch."""
            anfrage = json.dumps({"input": text, "voice": stimme, "response_format": "wav",
                                  "language": SPRACHNAME[_s[text]]}).encode()
            req = urllib.request.Request(f"{url}/v1/audio/speech", data=anfrage,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=300) as r:
                daten, rate = sf.read(io.BytesIO(r.read()), dtype="float32", always_2d=True)
            daten = daten.mean(axis=1)
            if rate != bt.RATE:
                n = int(round(len(daten) * bt.RATE / rate))
                daten = np.interp(np.linspace(0, len(daten) - 1, n),
                                  np.arange(len(daten)), daten).astype(np.float32)
            return daten

        bt.sprich = sprich
        bt.baue_szene(name, {"turns": [(w, t) for w, _, t in turns]}, tts, HIER)
        wahrheit[name] = [{"sprecher": w, "sprache": s, "text": t} for w, s, t in turns]
        print("gebaut:", name)
    (HIER / "szenen.json").write_text(json.dumps(wahrheit, ensure_ascii=False, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
