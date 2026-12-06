#!/usr/bin/env python3
"""ASR-Vergleich Ende zu Ende ueber die laufende Oberflaeche.

Geht genau den Weg des Produkts: Aufnahme an /api/diarisieren, dann jedes
Segment einzeln an /api/transkript, die Texte hintereinander gegen die
Szenenreferenz. Gemessen wird also die ASR so, wie sie im Produkt arbeitet —
auf Sprecherbeitraegen, nicht auf der ganzen Datei. Kurze Einwortbeitraege
("Ja.", "Gut.") haben dabei keinen Kontext und sind die schwerste Stelle.

Szenen, Referenztexte und WER-Rechnung kommen aus dem Geschwister-Repository
southbyte-tts (testset/diarisierung, eval/asr_szenen.py), damit die Zahlen mit
den dortigen ASR-Messungen vergleichbar bleiben. Mit --gemischt laufen
stattdessen die deutsch-englischen Szenen aus eval/gemischt/; dort zaehlt
zusaetzlich, wie viele Beitraege die richtige Sprache bekamen (Wahrheit aus
der RTTM, je Segment nach groesster Ueberschneidung).

    docker compose up -d
    python3 eval/vergleich_asr.py kombi
    python3 eval/vergleich_asr.py kombi-auto --gemischt --sprache auto
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

import requests

HIER = Path(__file__).resolve().parent
TTS_EVAL = HIER.parents[1] / "southbyte-tts" / "eval"
sys.path[:0] = [str(TTS_EVAL), str(TTS_EVAL / "diarisierung")]
from asr_szenen import TESTSET, UEBERLAPPUNG, vergleichbar, wer  # noqa: E402
from baue_testaudio import SZENEN  # noqa: E402


def gemischte_szenen() -> dict:
    """Name -> (wav, Referenz, [(start, ende, sprache)]) aus eval/gemischt/."""
    ordner = HIER / "gemischt"
    wahrheit = json.loads((ordner / "szenen.json").read_text(encoding="utf-8"))
    aus = {}
    for name, turns in wahrheit.items():
        zeiten = [z.split() for z in (ordner / f"{name}.rttm").read_text().splitlines()]
        spans = [(float(z[3]), float(z[3]) + float(z[4]), t["sprache"]) for z, t in zip(zeiten, turns, strict=False)]
        aus[name] = ((ordner / f"{name}.wav").read_bytes(), " ".join(t["text"] for t in turns), spans)
    return aus


def sprache_soll(spans: list, start: float, ende: float) -> str:
    return max(spans, key=lambda sp: min(sp[1], ende) - max(sp[0], start))[2]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("label", help="Name des Laufs, landet im Dateinamen des Ergebnisses")
    ap.add_argument("--web", default="http://127.0.0.1:8030")
    ap.add_argument("--sprache", default="de")
    ap.add_argument("--gemischt", action="store_true", help="deutsch-englische Szenen")
    args = ap.parse_args()
    if args.gemischt:
        quellen = gemischte_szenen()
    else:
        quellen = {n: ((TESTSET / f"{n}.wav").read_bytes(), " ".join(t[1] for t in sz["turns"]), None)
                   for n, sz in SZENEN.items()}
    zeilen = []
    for name, (wav, ref, spans) in quellen.items():
        t0 = time.perf_counter()
        d = requests.post(f"{args.web}/api/diarisieren",
                          files={"datei": (f"{name}.wav", wav)}, timeout=600).json()
        td = time.perf_counter() - t0
        beitraege = []
        for s in d["segmente"]:
            # Weg B bringt den Text mit der Zeitachse; dann nicht nachfragen.
            r = {"text": s["text"], "sprache": None} if s.get("text") else requests.post(
                f"{args.web}/api/transkript", timeout=600,
                data={"kennung": d["kennung"], "start": s["start"],
                      "ende": s["ende"], "sprache": args.sprache}).json()
            b = {"sprecher": s.get("sprecher"), "start": s["start"], "ende": s["ende"],
                 "text": r.get("text", ""), "sprache": r.get("sprache"),
                 "sprache_quelle": r.get("sprache_quelle")}
            if spans:
                b["sprache_soll"] = sprache_soll(spans, s["start"], s["ende"])
            beitraege.append(b)
        ta = time.perf_counter() - t0 - td
        requests.post(f"{args.web}/api/aufnahme/loeschen", data={"kennung": d["kennung"]}, timeout=30)
        hyp = " ".join(b["text"] for b in beitraege)
        w = wer(vergleichbar(hyp), vergleichbar(ref))
        richtig = None
        if spans:
            richtig = sum((b["sprache"] or "").split("-")[0].lower() == b["sprache_soll"]
                          for b in beitraege)
        zeilen.append({"szene": name, "wer": round(w, 4), "segmente": len(beitraege),
                       "sprache_richtig": richtig,
                       "diarisierung_s": round(td, 2), "asr_s": round(ta, 2),
                       "ueberlappung": name in UEBERLAPPUNG, "referenz": ref,
                       "beitraege": beitraege})
        extra = f"  Sprache {richtig}/{len(beitraege)} richtig" if spans else ""
        print(f"  {name:24} WER {w:.3f}  {len(beitraege)} Segmente  asr {ta:.1f}s{extra}")
    ohne = [z["wer"] for z in zeilen if not z["ueberlappung"]]
    erg = {"label": args.label, "datum": date.today().isoformat(), "sprache": args.sprache,
           "testsatz": "gemischt" if args.gemischt else "szenen",
           "wer_mittel_ohne_ueberlappung": round(sum(ohne) / len(ohne), 4),
           "szenen": zeilen}
    if not args.gemischt:
        erg["wer_ueberlappung"] = next(z["wer"] for z in zeilen if z["ueberlappung"])
    else:
        erg["sprache_richtig"] = f"{sum(z['sprache_richtig'] for z in zeilen)}/" \
                                 f"{sum(z['segmente'] for z in zeilen)}"
    satz = "_gemischt" if args.gemischt else ""
    ziel = HIER / "ergebnisse" / f"{erg['datum']}_asr_e2e{satz}_{args.label}.json"
    ziel.write_text(json.dumps(erg, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{args.label}: WER {erg['wer_mittel_ohne_ueberlappung']:.3f}"
          + (f", Ueberlappung {erg['wer_ueberlappung']:.3f}" if not args.gemischt
             else f", Sprache {erg['sprache_richtig']} richtig") + f" -> {ziel.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
