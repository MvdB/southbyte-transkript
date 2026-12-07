#!/usr/bin/env python3
"""Fehlende Modelle beim Start laden, wenn MODELLE_LADEN=1.

Zwei Betriebsarten: Der Modellspeicher wird fertig eingehaengt (compose: ein
Ordner, nur lesend), oder der Container laedt beim ersten Start selbst in ein
beschreibbares Volume (Kubernetes: der PVC) und nimmt die Modelle bei jedem
weiteren Start von dort. Geladen werden nur die getesteten Revisionen und nur
die Dateien, die die Dienste brauchen; die Diarisierung prueft ihre Datei
danach wie immer gegen MODELL_SHA256.

Erst in einen Nachbarordner, dann umbenannt: ein abgebrochener Download gilt
beim naechsten Start nicht als fertig, sondern wird fortgesetzt. HF_TOKEN wird
benutzt, wenn er gesetzt ist; die Modelle sind frei, ein Token hebt nur die
Grenzen fuer anonyme Abrufe.
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

# Das Image ist sonst offline (HF_HUB_OFFLINE=1); nur dieser Schritt darf ins
# Netz, und zwar ohne Xet (dessen Cache wuerde das kleine $HOME fuellen) und mit
# Zeitgrenzen, damit ein haengender Abruf nicht ewig steht.
os.environ.update(HF_HUB_OFFLINE="0", HF_HUB_DISABLE_XET="1",
                  HF_HUB_DOWNLOAD_TIMEOUT="60", HF_HUB_ETAG_TIMEOUT="30")

DIARISIERUNG = Path(os.environ.get(
    "MODELL", "/modelle/nvidia--Nemotron-3-Diarization/Nemotron-3-Diarization.nemo"))
RUMBLE = Path(os.environ.get("RUMBLE_MODELL", "/modelle/Reson8--Rumble-2-Flash"))

# Repository, getestete Revision, Zielordner, Datei, an der man "fertig" erkennt,
# und die Dateien, die geladen werden.
MODELLE = [
    ("nvidia/Nemotron-3-Diarization", "52a432672732425e4c19765b9fec9b5810e6f4ba",
     DIARISIERUNG.parent, DIARISIERUNG.name, [DIARISIERUNG.name]),
    ("Reson8/Rumble-2-Flash", "95bd5f9133a2398e5e48a98c089fe48e122bde97",
     RUMBLE, "model.safetensors", ["*.json", "*.jinja", "merges.txt", "model.safetensors", "LICENSE"]),
]


def laden(repo: str, revision: str, ziel: Path, merkmal: str, dateien: list[str]) -> None:
    if (ziel / merkmal).exists():
        print(f"[modelle] {repo}: vorhanden", flush=True)
        return
    from huggingface_hub import snapshot_download

    zwischen = ziel.with_name(ziel.name + ".laden")
    print(f"[modelle] {repo}@{revision[:7]}: lade nach {ziel}", flush=True)
    t0 = time.time()
    snapshot_download(repo_id=repo, revision=revision, local_dir=zwischen,
                      allow_patterns=dateien, token=os.environ.get("HF_TOKEN") or None)
    if not (zwischen / merkmal).exists():
        raise RuntimeError(f"{merkmal} fehlt nach dem Laden")
    shutil.rmtree(zwischen / ".cache", ignore_errors=True)
    if ziel.exists():
        shutil.rmtree(ziel)  # ein unvollstaendiger Altstand ohne Merkmal
    zwischen.rename(ziel)
    print(f"[modelle] {repo}: fertig nach {time.time() - t0:.0f} s", flush=True)


def main() -> int:
    if os.environ.get("MODELLE_LADEN", "0") != "1":
        return 0
    try:
        for eintrag in MODELLE:
            laden(*eintrag)
    except Exception as e:  # noqa: BLE001 — jeder Fehler beendet den Start mit Klartext
        print(f"[modelle] Laden fehlgeschlagen: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
