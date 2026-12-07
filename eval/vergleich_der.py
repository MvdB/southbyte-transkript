#!/usr/bin/env python3
"""Diarisierung gegen eine RTTM-Wahrheit: wie gut trennt der Dienst die Sprecher?

Fragt die laufenden Dienste ueber ihre HTTP-Schnittstelle — bewertet wird also
genau das, was das Produkt liefert, nicht ein Modellaufruf daneben.

Die DER-Rechnung kommt aus NeMo (`score_labels_from_rttm_labels`, intern
md-eval, der NIST-Standard). Eine eigene Implementierung wuerde am Ende sich
selbst messen. Deshalb laeuft dieses Skript im Kombi-Container, der NeMo
ohnehin mitbringt, als eigener Container im compose-Netz (Befehl in
eval/README.md):

    docker run --rm --network southbyte-transkript_default ... \
      --entrypoint python3 ghcr.io/mvdb/southbyte-transkript-kombi:<version> \
      /eval/vergleich_der.py --manifest /daten/manifest.jsonl --dienst kombi=http://kombi:8020

Zwei Strengegrade, weil die Zahl ohne diese Angabe nicht lesbar ist:
  streng   collar=0,00, Ueberlappung zaehlt mit
  ueblich  collar=0,25, Ueberlappung ignoriert — dieselbe Vorhersage sieht so
           besser aus
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests


def hole(url: str, wav: Path) -> dict:
    with wav.open("rb") as f:
        r = requests.post(f"{url}/diarisieren", files={"datei": (wav.name, f)}, timeout=3600)
    r.raise_for_status()
    return r.json()


def als_labels(segmente: list[dict]) -> list[str]:
    """NeMo erwartet "start ende sprecher" je Zeile."""
    return [f"{s['start']:.3f} {s['ende']:.3f} {s['sprecher']}" for s in segmente]


def bewerte(ref, hyp, name, collar, ohne_ueberlappung):
    from nemo.collections.asr.metrics.der import score_labels_from_rttm_labels
    e = score_labels_from_rttm_labels(ref_labels_list=[(name, ref)],
                                      hyp_labels_list=[(name, hyp)],
                                      collar=collar, ignore_overlap=ohne_ueberlappung,
                                      verbose=False)
    if e is None:
        return None
    # Die Zahlen stehen im dritten Element: (DER, FA, MISS, Verwechslung).
    der, fa, miss, verw = (float(x) for x in e[2])
    return {"DER": round(der, 4), "FA": round(fa, 4), "MISS": round(miss, 4),
            "VERWECHSLUNG": round(verw, 4)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--dienst", action="append", required=True,
                    metavar="NAME=URL", help="mehrfach angebbar")
    ap.add_argument("--ziel", type=Path, help="Ergebnis als JSON")
    a = ap.parse_args()

    from nemo.collections.asr.parts.utils.speaker_utils import rttm_to_labels

    dienste = dict(d.split("=", 1) for d in a.dienst)
    szenen = [json.loads(z) for z in a.manifest.read_text().splitlines() if z.strip()]
    # Relative Pfade im Manifest gelten relativ zu seinem Ordner.
    basis = a.manifest.resolve().parent
    for s in szenen:
        for k in ("audio_filepath", "rttm_filepath"):
            if s.get(k) and not Path(s[k]).is_absolute():
                s[k] = str(basis / s[k])
    bericht: dict = {"dienste": dienste, "szenen": {}}

    for s in szenen:
        name = s.get("szene") or Path(s["audio_filepath"]).stem
        ref = rttm_to_labels(s["rttm_filepath"])
        bericht["szenen"][name] = {"dauer_s": s["duration"],
                                   "sprecher_wahr": s.get("num_speakers")}
        for dienst, url in dienste.items():
            t0 = time.time()
            try:
                d = hole(url, Path(s["audio_filepath"]))
            except Exception as e:  # noqa: BLE001 — ein toter Dienst darf den Rest nicht kippen
                bericht["szenen"][name][dienst] = {"fehler": f"{type(e).__name__}: {e}"}
                continue
            hyp = als_labels(d["segmente"])
            bericht["szenen"][name][dienst] = {
                "sprecher_gefunden": len(d["sprecher"]),
                "segmente": len(d["segmente"]),
                "rechenzeit_s": d.get("rechenzeit_s"),
                "wanduhr_s": round(time.time() - t0, 2),
                "streng": bewerte(ref, hyp, name, 0.0, False),
                "ueblich": bewerte(ref, hyp, name, 0.25, True),
            }

    kopf = f"{'Szene':26}" + "".join(f"{d:>28}" for d in dienste)
    print(kopf)
    print("-" * len(kopf))
    for name, z in bericht["szenen"].items():
        zeile = f"{name:26}"
        for dienst in dienste:
            e = z.get(dienst, {})
            if "fehler" in e:
                zeile += f"{'FEHLER':>28}"
            else:
                zeile += (f"{e['sprecher_gefunden']} Spr · "
                          f"{e['streng']['DER'] * 100:5.1f}% / "
                          f"{e['ueblich']['DER'] * 100:5.1f}%").rjust(28)
        print(zeile)
    print("\nDER streng (collar 0, mit Ueberlappung) / ueblich (collar 0,25, ohne).")
    for dienst in dienste:
        werte = [z[dienst]["streng"]["DER"] for z in bericht["szenen"].values()
                 if "streng" in z.get(dienst, {})]
        if werte:
            print(f"  {dienst}: Mittel streng {sum(werte) / len(werte) * 100:.1f}% "
                  f"ueber {len(werte)} Szenen")

    if a.ziel:
        a.ziel.write_text(json.dumps(bericht, indent=2, ensure_ascii=False))
        print(f"\nGeschrieben: {a.ziel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
