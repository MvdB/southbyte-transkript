"""Audiopruefung und Umwandlung, gemeinsam fuer Diarisierung und ASR.

Nur Container, die eine Aufnahme sein koennen. Alles andere — HLS-Playlists,
concat-Listen und aehnliche Formate, die weitere Dateien oder Netzadressen
nachladen — wird abgewiesen, bevor ffmpeg es oeffnet. Zusaetzlich darf ffmpeg
nur lokale Dateien lesen (protocol_whitelist), und jeder Aufruf hat eine
Zeitgrenze.

Dazu eine Obergrenze fuer die Dauer: Stille packt FLAC oder Opus auf fast
nichts zusammen, gemessen 10 h in 6,8 MB, ausgepackt 1,1 GB WAV. Ohne Grenze
wird aus einem erlaubten 200-MB-Upload eine WAV von rund 30 GB und eine
Diarisierung, die keine GPU haelt. Geprueft wird zweimal: vorab die Dauer, die
der Container angibt, und beim Umwandeln hart mit -t, denn die Angabe kann
fehlen oder luegen. Was ueber die Grenze geht, schreibt ffmpeg gar nicht erst.

Auch im Container gilt eine Liste: mkv oder mp4 duerfen sonst jeden der
mehreren hundert Decoder von ffmpeg ansprechen. Erlaubt sind die Audio-Codecs,
in denen Aufnahmen tatsaechlich vorkommen, und ffmpeg darf nur deren Decoder
oeffnen (codec_whitelist). Videospuren werden gar nicht erst dekodiert.

Fehlertexte nach aussen bleiben allgemein; ffmpeg-Befehlszeilen und
Temp-Pfade stehen nur im Protokoll des Containers.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import wave
from pathlib import Path

from fastapi import HTTPException, UploadFile

FORMATE = {"wav", "mp3", "flac", "ogg", "aac", "w64", "caf", "matroska,webm",
           "mov,mp4,m4a,3gp,3g2,mj2"}
NUR_DATEIEN = ["-protocol_whitelist", "file"]
# Schon ffprobe oeffnet nur Demuxer dieser Formate; alles andere scheitert, bevor
# ein fremder Demuxer die Datei liest.
DEMUXER = ",".join(sorted({f.split(",")[0] for f in FORMATE}))
# Codec, wie ffprobe ihn meldet -> Decoder, die ffmpeg dafuer oeffnen darf.
CODECS = {
    **{c: [c] for c in ("pcm_s16le", "pcm_s16be", "pcm_s24le", "pcm_s32le", "pcm_f32le",
                        "pcm_f64le", "pcm_u8", "pcm_alaw", "pcm_mulaw", "flac", "alac", "eac3")},
    "mp3": ["mp3float", "mp3"], "mp2": ["mp2float", "mp2"], "aac": ["aac", "aac_fixed"],
    "vorbis": ["vorbis", "libvorbis"], "opus": ["opus", "libopus"],
    "ac3": ["ac3", "ac3_fixed"], "amr_nb": ["amrnb"], "amr_wb": ["amrwb"],
}
DECODER = ",".join(sorted({d for liste in CODECS.values() for d in liste}))
FFMPEG_ZEIT_S = 600
MAX_DAUER_S = float(os.environ.get("MAX_DAUER_S", "14400"))
RATE = 16000


def zu_lang() -> HTTPException:
    return HTTPException(413, f"Aufnahme laenger als {MAX_DAUER_S / 3600:g} h")


def annehmen(datei: UploadFile, ordner: Path) -> Path:
    """Upload auf die Platte legen, ohne ihn ganz in den Speicher zu lesen — und
    nie unter dem gelieferten Dateinamen (Pfad-Traversal)."""
    ziel = ordner / "eingang"
    with ziel.open("wb") as f:
        shutil.copyfileobj(datei.file, f, 1 << 20)
    datei.file.close()
    return ziel


def pruefe_audio(pfad: Path) -> list[str]:
    """Format, Codec und angegebene Dauer pruefen; liefert die Eingangsoptionen
    fuer ffmpeg."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", *NUR_DATEIEN,
                            "-format_whitelist", DEMUXER, "-show_entries",
                            "format=format_name,duration:stream=codec_type,codec_name",
                            "-of", "json", str(pfad)],
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as e:
        raise HTTPException(415, "Datei nicht lesbar") from e
    try:
        angaben = json.loads(r.stdout or "{}")
    except ValueError:
        angaben = {}
    fmt = angaben.get("format", {}).get("format_name", "")
    if r.returncode != 0 or fmt not in FORMATE:
        raise HTTPException(415, "Kein unterstuetztes Audioformat "
                                 "(WAV, MP3, M4A, FLAC, OGG, WebM).")
    ton = [s.get("codec_name") for s in angaben.get("streams", []) if s.get("codec_type") == "audio"]
    # Umgewandelt wird die erste Tonspur (-map 0:a:0), also zaehlt deren Codec.
    if not ton or ton[0] not in CODECS:
        raise HTTPException(415, "Kein unterstuetzter Audio-Codec in der Datei.")
    try:
        angegeben = float(angaben["format"].get("duration", "nan"))
    except ValueError:
        angegeben = float("nan")  # "N/A": dann greift -t beim Umwandeln
    if angegeben > MAX_DAUER_S:
        raise zu_lang()
    return [*NUR_DATEIEN, "-codec_whitelist", DECODER, "-f", fmt.split(",")[0]]


def nach_wav(quelle: Path, ziel: Path, ab: float | None = None,
             laenge: float | None = None) -> None:
    """Auf 16 kHz Mono als 16-bit-WAV bringen, hoechstens MAX_DAUER_S lang —
    ohne ab das Ganze, mit ab und laenge ein Fenster daraus."""
    befehl = ["ffmpeg", "-loglevel", "error", "-nostdin", "-y"]
    if ab is not None:
        befehl += ["-ss", f"{ab:.3f}"]
    hoechstens = MAX_DAUER_S + 1 if laenge is None else min(laenge, MAX_DAUER_S + 1)
    befehl += [*pruefe_audio(quelle), "-i", str(quelle), "-t", f"{hoechstens:.3f}",
               "-map", "0:a:0", "-vn", "-sn", "-dn",
               "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", str(ziel)]
    try:
        subprocess.run(befehl, check=True, timeout=FFMPEG_ZEIT_S,
                       capture_output=True, text=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        meldung = e.stderr or ""
        if isinstance(meldung, bytes):
            meldung = meldung.decode(errors="replace")
        print(f"[ffmpeg] {type(e).__name__}: {meldung.strip()[-500:]}",
              file=sys.stderr, flush=True)
        raise HTTPException(400, "Audio nicht lesbar") from e
    if wav_dauer(ziel) > MAX_DAUER_S:
        raise zu_lang()


def wav_dauer(pfad: Path) -> float:
    with wave.open(str(pfad)) as w:
        return w.getnframes() / w.getframerate()
