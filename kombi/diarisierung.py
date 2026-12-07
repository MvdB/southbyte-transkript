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

import hashlib
import os
import shutil
import tempfile
import sys
import threading
import time
from pathlib import Path

import torch
import uvicorn
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from audio import annehmen, nach_wav, wav_dauer

GERAET = os.environ.get("GERAET", "cuda")
MODELL = os.environ.get("MODELL", "/modelle/nvidia--Nemotron-3-Diarization/Nemotron-3-Diarization.nemo")
# Pruefsumme der .nemo-Datei. Das Archiv enthaelt mit pickle gespeicherte
# Gewichte; eine untergeschobene Datei im Modellspeicher koennte beim Laden Code
# ausfuehren. Vorgabe ist die Datei der Revision, die das README zum
# Herunterladen nennt. Leer schaltet die Pruefung ab (eigenes Modell).
MODELL_SHA256 = os.environ.get(
    "MODELL_SHA256", "867c53f552998f772e5b5e5c082962ae85ee7ca5669c2bc17d7f615133d4e96d")

torch.set_num_threads(int(os.environ.get("THREADS", "8")))
app = FastAPI(title="southbyte-transkript · Diarisierung")
_modell = None
_pruefsumme_ok: bool | None = None
_pruefen = threading.Lock()


def pruefsumme_ok() -> bool:
    """Einmal je Prozess gerechnet (200 MB, rund 1 s), danach gemerkt."""
    global _pruefsumme_ok
    with _pruefen:
        if _pruefsumme_ok is None and Path(MODELL).exists():
            if not MODELL_SHA256:
                _pruefsumme_ok = True
            else:
                h = hashlib.sha256()
                with open(MODELL, "rb") as f:
                    for block in iter(lambda: f.read(1 << 20), b""):
                        h.update(block)
                _pruefsumme_ok = h.hexdigest() == MODELL_SHA256
                if not _pruefsumme_ok:
                    print(f"[pruefsumme] {MODELL}: {h.hexdigest()} statt {MODELL_SHA256}",
                          file=sys.stderr, flush=True)
        return bool(_pruefsumme_ok)


def modell():
    global _modell
    if _modell is None:
        if not pruefsumme_ok():
            raise HTTPException(503, "Modelldatei fehlt oder passt nicht zur Pruefsumme")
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
    # Ohne Leserecht (MODELLE_GID nicht gesetzt) klar melden statt mit 500.
    try:
        da = Path(MODELL).exists()
        echt = da and pruefsumme_ok()
        status = "ok" if echt else ("Pruefsumme falsch" if da else "Modell fehlt")
    except OSError:
        echt, status = False, "Modell nicht lesbar"
    return {"status": status, "modell_vorhanden": echt, "geladen": _modell is not None}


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
