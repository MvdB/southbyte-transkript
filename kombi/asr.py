#!/usr/bin/env python3
"""ASR-Dienst mit Rumble: ein Zeitfenster rein, der gesprochene Text raus.

  POST /transkribieren  multipart: datei=<audio>, start, ende, sprache
                        -> {"text": ..., "sprache": ..., "rechenzeit_s": ...}
  GET  /health

Das Modell (Reson8/Rumble-2-Flash, 0,5B) laeuft hier im Prozess ueber
transformers, ohne vorab reservierten KV-Cache: gemessen 3,2 GB Spitze bei
einem 2-min-Stueck.

Ohne vorgegebene Sprache bestimmt das Modell die Sprache selbst. Daraus kommt
das Feld "sprache" — bei "auto" fuer jeden Beitrag einzeln, das ist der Weg
fuer gemischtsprachige Besprechungen.
"""
from __future__ import annotations

import io
import os
import tempfile
import threading
import time
import wave
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile

from audio import RATE, annehmen, nach_wav

RUMBLE_MODELL = os.environ.get("RUMBLE_MODELL", "/modelle/Reson8--Rumble-2-Flash")
GERAET = os.environ.get("GERAET", "cuda")
MINDESTLAENGE = float(os.environ.get("MINDESTLAENGE", "0.25"))
# Rand um das Segment: die Diarisierung setzt die Grenze am Sprechbeginn, das
# erste Phonem liegt davor.
RAND = float(os.environ.get("RAND", "0.3"))
# Laengere Beitraege gehen in Stuecken an das Modell, damit kein Fenster das
# Kontextlimit sprengt (gemessen ~13 Token je Sekunde Audio, 4096 reichen fuer
# gut 3 min; 120 s laesst Platz fuer den Text). Geschnitten wird an der
# leisesten Stelle nahe der Grenze, nicht mitten im Wort.
STUECK_S = float(os.environ.get("STUECK_S", "120"))
# Modelloptionen, siehe chat_template.jinja des Modells. Ziffern an, weil ein
# Protokoll "3 Punkte" lesbarer zeigt als "drei Punkte"; Fuellwoerter aus.
ZIFFERN = os.environ.get("ZIFFERN", "1") == "1"
FUELLWOERTER = os.environ.get("FUELLWOERTER", "0") == "1"
WORTGETREU = os.environ.get("WORTGETREU", "1") == "1"

# Die Oberflaeche schickt Sprachkuerzel, das Modell will englische Namen.
SPRACHEN = {"de": "German", "en": "English", "fr": "French", "es": "Spanish",
            "it": "Italian", "pt": "Portuguese", "nl": "Dutch", "pl": "Polish",
            "tr": "Turkish", "ru": "Russian", "uk": "Ukrainian"}
KUERZEL = {v: k for k, v in SPRACHEN.items()}

app = FastAPI(title="southbyte-transkript · ASR")
_tf: tuple | None = None
_sperre = threading.Lock()


def tf() -> tuple:
    """Prozessor und Modell, beim ersten Aufruf geladen."""
    global _tf
    if _tf is None:
        if not (Path(RUMBLE_MODELL) / "config.json").exists():
            raise HTTPException(503, "Modell fehlt im Modellspeicher")
        import torch
        from transformers import AutoModelForMultimodalLM, AutoProcessor
        t0 = time.time()
        proc = AutoProcessor.from_pretrained(RUMBLE_MODELL)
        # Nur safetensors, nie pickle; eigener Code aus dem Modellordner
        # (trust_remote_code) bleibt ohnehin aus.
        m = AutoModelForMultimodalLM.from_pretrained(RUMBLE_MODELL, dtype=torch.bfloat16,
                                                     use_safetensors=True)
        m = m.to(GERAET).eval()
        print(f"[laden] {time.time() - t0:.1f}s auf {GERAET}", flush=True)
        _tf = (proc, m)
    return _tf


def schnitt(quelle: Path, ziel: Path, start: float, ende: float) -> None:
    """Fenster ausschneiden und auf 16 kHz Mono bringen."""
    a = max(0.0, start - RAND)
    nach_wav(quelle, ziel, a, ende - a + RAND)


def stuecke(wav: bytes) -> list[bytes]:
    """WAV (16 kHz, 16 bit, mono) in Stuecke <= STUECK_S teilen, Schnitt an der
    leisesten 50-ms-Stelle in den letzten 10 s vor der Grenze."""
    import numpy as np

    with wave.open(io.BytesIO(wav)) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    grenze = int(STUECK_S * RATE)
    if len(pcm) <= grenze:
        return [wav]
    fenster, such = RATE // 20, 10 * RATE
    teile, pos = [], 0
    while len(pcm) - pos > grenze:
        bereich = pcm[pos + grenze - such: pos + grenze].astype(np.float32)
        energie = [float(np.mean(bereich[i:i + fenster] ** 2))
                   for i in range(0, len(bereich) - fenster, fenster)]
        schnitt_bei = pos + grenze - such + int(np.argmin(energie)) * fenster
        teile.append(pcm[pos:schnitt_bei])
        pos = schnitt_bei
    teile.append(pcm[pos:])
    aus = []
    for t in teile:
        puffer = io.BytesIO()
        with wave.open(puffer, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(t.tobytes())
        aus.append(puffer.getvalue())
    return aus


def frage(wav: bytes, sprache: str | None) -> tuple[str, str | None]:
    """Ein Stueck an Rumble; liefert (Text, erkannte Sprache als Kuerzel)."""
    import numpy as np
    import torch

    with wave.open(io.BytesIO(wav)) as w:
        ton = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    # Laden und Rechnen unter einer Sperre: eine Generierung zur Zeit, und zwei
    # erste Anfragen gleichzeitig laden das Modell nicht zweimal.
    with _sperre, torch.inference_mode():
        proc, m = tf()
        # Der Prozessor reicht die Optionen an das chat_template des Modells
        # weiter (geprueft am gerenderten Prompt).
        eingabe = proc.apply_transcription_request(
            audio=ton, language=sprache, digits=ZIFFERN, filler=FUELLWOERTER,
            verbatim=WORTGETREU).to(m.device, dtype=m.dtype)
        aus = m.generate(**eingabe, max_new_tokens=2048, do_sample=False)
    neu = aus[:, eingabe["input_ids"].shape[-1]:]
    teil = proc.decode(neu, return_format="parsed")[0]
    erkannt = teil.get("language") or sprache
    return (teil.get("transcription") or "").strip(), KUERZEL.get(erkannt or "", (erkannt or "").lower() or None)


@app.get("/health")
def health() -> dict:
    # Ohne Leserecht (MODELLE_GID nicht gesetzt) klar melden statt mit 500.
    try:
        da = (Path(RUMBLE_MODELL) / "config.json").exists()
        status = "ok" if da else "Modell fehlt"
    except OSError:
        da, status = False, "Modell nicht lesbar"
    return {"status": status, "modell_vorhanden": da, "geladen": _tf is not None}


# Synchron, im Threadpool: ffmpeg und das Modell blockieren dann nur ihren
# Thread, /health antwortet weiter (siehe diarisierung.py).
@app.post("/transkribieren")
def transkribieren(datei: UploadFile = File(...), start: float = Form(0.0),
                   ende: float = Form(0.0), sprache: str = Form("de")) -> dict:
    if ende - start < MINDESTLAENGE:
        return {"text": "", "rechenzeit_s": 0.0, "hinweis": "Segment zu kurz"}
    # "auto" (oder eine unbekannte Sprache) laesst das Modell selbst erkennen.
    vorgabe = SPRACHEN.get(sprache)
    with tempfile.TemporaryDirectory() as tmp:
        roh = annehmen(datei, Path(tmp))
        wav = Path(tmp) / "fenster.wav"
        schnitt(roh, wav, start, ende)
        t0 = time.time()
        texte, erkannt = [], []
        for teil in stuecke(wav.read_bytes()):
            text, spr = frage(teil, vorgabe)
            texte.append(text)
            erkannt.append(spr)
        rechenzeit = time.time() - t0
    return {"text": " ".join(t for t in texte if t),
            "sprache": next((s for s in erkannt if s), sprache),
            "rechenzeit_s": round(rechenzeit, 2)}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8021")),
                server_header=False)
