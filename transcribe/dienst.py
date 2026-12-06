#!/usr/bin/env python3
"""Weg B: Nemotron-3.5-Transcribe beantwortet beide Schnittstellen der Oberflaeche.

Ein Modell fuer Sprecher und Text. vLLM laeuft im selben Container auf
127.0.0.1:8000; dieser Dienst nimmt die Aufnahme an, prueft und wandelt sie wie
Weg A (audio.py) und fragt das Modell nach einem Transkript mit Sprecher-Tags
und Wortzeiten (Middleware aus NeMo Speech, capture_ctc_timestamps).

  POST /diarisieren    multipart: datei=<audio> -> {"segmente": [{start, ende, sprecher, text}]}
  POST /normalisieren  multipart: datei=<audio> -> audio/wav (16 kHz, mono)
  POST /transkribieren multipart: datei, start, ende, sprache -> {"text": ...}
  GET  /health

Die Segmente bringen ihren Text gleich mit; die Oberflaeche fragt dann nicht
mehr je Beitrag nach.
"""
from __future__ import annotations

import base64
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from audio import annehmen, nach_wav, wav_dauer

VLLM = os.environ.get("VLLM_URL", "http://127.0.0.1:8000")
MODELLNAME = "transcribe"
# Empfehlungen der Modellkarte: Sprecher-Tags plus Wortzeiten; fuer ein Fenster
# ohne Sprecher das wortgetreue Transkript in der gesprochenen Sprache.
MIT_SPRECHERN = ("Transcribe this audio with punctuation and capitalization. Include all spoken "
                 "words and verbal fillers. Write numbers in their standard written form. "
                 "Put speaker tags <spk:0> <spk:1> <spk:2> <spk:3> on the transcription.")
NUR_TEXT = ("Audio transcription. Language: as spoken. Wording: verbatim, including fillers and "
            "repetitions. Formatting: punctuation and capitalization. Output: transcript only.")
# Ab dieser Pause beginnt auch beim selben Sprecher ein neues Segment; die
# Oberflaeche fasst bis MAX_LUECKE_S wieder zusammen.
PAUSE_S = float(os.environ.get("PAUSE_S", "1.0"))
# 1: Text aus den Wortzeiten des einen Durchgangs. 0: nur die Zeitachse; die
# Oberflaeche laesst jedes Segment einzeln aus seinem Fenster schreiben.
WORTZEITEN = os.environ.get("WORTZEITEN", "1") == "1"

app = FastAPI(title="southbyte-transkript · Transcribe")
# Eine Aufnahme zur Zeit, wie bei Weg A: eine Stunde Audio belegt einen guten
# Teil des Kontexts, mehrere zugleich verdraengen sich.
_rechnen = threading.Lock()


def frage(wav: Path, prompt: str, zeiten: bool) -> dict:
    body = {"model": MODELLNAME, "temperature": 0, "max_tokens": 16384,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "audio_url", "audio_url": {
                    "url": "data:audio/wav;base64," + base64.b64encode(wav.read_bytes()).decode()}}]}],
            "chat_template_kwargs": {"enable_thinking": False}, "skip_special_tokens": False}
    if zeiten:
        body["mm_processor_kwargs"] = {"capture_ctc_timestamps": True}
    try:
        r = httpx.post(f"{VLLM}/v1/chat/completions", json=body, timeout=3600)
        r.raise_for_status()
    except httpx.HTTPError as e:
        print(f"[vllm] {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        raise HTTPException(503, "Modell nicht bereit") from e
    return r.json()


def segmente(zeiten: dict) -> list[dict]:
    """Zeitachse aus den Sprechersegmenten des Modells, Text aus den Woertern.

    Die Modellkarte empfiehlt fuer die Sprechertrennung die Segmente
    (``diarization``), nicht die Wortzeiten. Ein Wort kommt nur in ein Segment,
    in das es zeitlich faellt UND dessen Sprecher es traegt. Widersprechen sich
    Wortzeit und Segment (gemessen: bei schnellen Wechseln setzt die Ausrichtung
    Woerter in den Beitrag des Naechsten), bleibt das Wort draussen; ein Segment
    ohne passendes Wort bekommt keinen Text, und die Oberflaeche laesst es
    einzeln aus seinem Zeitfenster schreiben. Lieber eine Anfrage mehr als ein
    Satz beim falschen Sprecher oder doppelt."""
    tag_zu_sprecher = {str(k): v for k, v in (zeiten.get("speaker_tag_to_diarization_speaker") or {}).items()}
    aus = [{"start": round(d["start"], 3), "ende": round(d["end"], 3),
            "sprecher": f"speaker_{d['speaker']}", "woerter": []}
           for d in sorted(zeiten.get("diarization") or [], key=lambda d: d["start"])]
    for w in zeiten.get("words") or []:
        sprecher = f"speaker_{tag_zu_sprecher.get(str(w.get('speaker')), w.get('speaker'))}"
        mitte = (w["start"] + w["end"]) / 2
        treffer = [s for s in aus if s["sprecher"] == sprecher and s["start"] - 0.2 <= mitte <= s["ende"] + 0.2]
        if treffer:
            min(treffer, key=lambda s: abs((s["start"] + s["ende"]) / 2 - mitte))["woerter"].append(w)
    for s in aus:
        s["text"] = " ".join(w["word"] for w in sorted(s.pop("woerter"), key=lambda w: w["start"]))
    return aus


@app.get("/health")
def health() -> dict:
    try:
        bereit = httpx.get(f"{VLLM}/health", timeout=3).status_code == 200
    except httpx.HTTPError:
        bereit = False
    return {"status": "ok" if bereit else "Modell laedt noch", "modell_vorhanden": bereit,
            "geladen": bereit}


@app.post("/normalisieren")
def normalisieren(datei: UploadFile = File(...)) -> FileResponse:
    tmp = Path(tempfile.mkdtemp())
    try:
        roh = annehmen(datei, tmp)
        wav = tmp / "audio.wav"
        nach_wav(roh, wav)
        roh.unlink()
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return FileResponse(wav, media_type="audio/wav",
                        background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True))


@app.post("/diarisieren")
def diarisieren(datei: UploadFile = File(...)) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        roh = annehmen(datei, Path(tmp))
        wav = Path(tmp) / "audio.wav"
        nach_wav(roh, wav)
        roh.unlink()
        dauer = wav_dauer(wav)
        with _rechnen:
            t0 = time.time()
            antwort = frage(wav, MIT_SPRECHERN, zeiten=True)
            rechenzeit = time.time() - t0
    zeiten = antwort.get("ctc_timestamps") or {}
    if not zeiten.get("diarization"):
        print(f"[zeitstempel] {zeiten.get('error') or 'keine Sprechersegmente'}", file=sys.stderr, flush=True)
        raise HTTPException(502, "Modell lieferte keine Zeitachse")
    if zeiten.get("error"):
        # Die Segmente kommen auch ohne Wortzeiten; dann fragt die Oberflaeche
        # den Text je Beitrag nach.
        print(f"[zeitstempel] Woerter: {zeiten['error']}", file=sys.stderr, flush=True)
    seg = segmente(zeiten)
    if not WORTZEITEN:
        for s in seg:
            s["text"] = ""
    return {"segmente": seg, "dauer_s": round(dauer, 2), "rechenzeit_s": round(rechenzeit, 2),
            "echtzeitfaktor": round(rechenzeit / dauer, 4) if dauer else None,
            "sprecher": sorted({s["sprecher"] for s in seg})}


@app.post("/transkribieren")
def transkribieren(datei: UploadFile = File(...), start: float = Form(0.0),
                   ende: float = Form(0.0), sprache: str = Form("de")) -> dict:
    """Ein Fenster ohne Sprecher; die Sprache bestimmt das Modell selbst."""
    with tempfile.TemporaryDirectory() as tmp:
        roh = annehmen(datei, Path(tmp))
        wav = Path(tmp) / "fenster.wav"
        a = max(0.0, start - 0.3)
        nach_wav(roh, wav, a, ende - a + 0.3)
        t0 = time.time()
        antwort = frage(wav, NUR_TEXT, zeiten=False)
    text = (antwort["choices"][0]["message"].get("content") or "").strip()
    return {"text": text, "sprache": None, "rechenzeit_s": round(time.time() - t0, 2)}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8020")),
                server_header=False)
