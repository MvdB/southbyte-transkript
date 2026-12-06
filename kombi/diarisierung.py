#!/usr/bin/env python3
"""Diarisierungs-Dienst: Audio rein, Sprechersegmente raus.

Beantwortet ausschliesslich "wer spricht wann". Der Text kommt aus dem
ASR-Dienst — das Modell kennt keine Woerter (so steht es auch in der
Modellkarte: "answers who spoke when").

  POST /diarisieren   multipart: datei=<audio>   -> {"segmente": [...]}
  POST /normalisieren multipart: datei=<audio>   -> audio/wav (16 kHz, mono)
  GET  /health
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
from pathlib import Path

import torch
import uvicorn
from fastapi import FastAPI, File, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from audio import annehmen, nach_wav, wav_dauer

GERAET = os.environ.get("GERAET", "cuda")
MODELL = os.environ.get("MODELL", "/modelle/nvidia--Nemotron-3-Diarization/Nemotron-3-Diarization.nemo")

torch.set_num_threads(int(os.environ.get("THREADS", "8")))
app = FastAPI(title="southbyte-transkript · Diarisierung")
_modell = None


def modell():
    global _modell
    if _modell is None:
        from nemo.collections.asr.models import SortformerEncLabelModel
        t0 = time.time()
        m = SortformerEncLabelModel.restore_from(MODELL, map_location=GERAET)
        m.eval()
        if GERAET == "cuda" and torch.cuda.is_available():
            m = m.to(torch.device("cuda"))
        print(f"[laden] {time.time() - t0:.1f}s auf {GERAET}", flush=True)
        _modell = m
    return _modell


# Eine Rechnung zur Zeit: zwei Aufnahmen gleichzeitig verdoppeln den
# GPU-Speicher, und auf einem MIG-Haeppchen ist der knapp. Die Handler sind
# bewusst synchron, FastAPI fuehrt sie im Threadpool aus: ffmpeg und das Modell
# blockieren dann nur ihren Thread, und /health antwortet weiter. Sonst faellt
# der Pod waehrend einer langen Aufnahme aus der Readiness, fuer alle.
_rechnen = threading.Lock()


@app.get("/health")
def health() -> dict:
    da = Path(MODELL).exists()
    return {"status": "ok" if da else "Modell fehlt", "modell_vorhanden": da,
            "geladen": _modell is not None}


@app.post("/normalisieren")
def normalisieren(datei: UploadFile = File(...)) -> FileResponse:
    """Die Aufnahme als WAV (16 kHz, mono, 16 bit), hoechstens MAX_DAUER_S lang.

    Daraus schneidet die Oberflaeche die Fenster fuer die ASR selbst aus, statt
    ihr fuer jeden Beitrag die ganze Aufnahme zu schicken."""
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
            roh_seg = modell().diarize(audio=[str(wav)], batch_size=1)
            rechenzeit = time.time() - t0

    seg = roh_seg[0] if isinstance(roh_seg, list) else roh_seg
    segmente = []
    for e in seg:
        if isinstance(e, str):
            a, b, wer = e.split()
            segmente.append({"start": float(a), "ende": float(b), "sprecher": wer})
        else:
            segmente.append({"start": float(e.start), "ende": float(e.end),
                             "sprecher": getattr(e, "label", None) or getattr(e, "speaker", None)})
    segmente.sort(key=lambda s: s["start"])
    return {"segmente": segmente, "dauer_s": round(dauer, 2),
            "rechenzeit_s": round(rechenzeit, 2),
            "echtzeitfaktor": round(rechenzeit / dauer, 4) if dauer else None,
            "sprecher": sorted({s["sprecher"] for s in segmente})}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8020")),
                server_header=False)
