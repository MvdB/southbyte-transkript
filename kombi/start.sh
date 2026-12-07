#!/usr/bin/env bash
# Beide Dienste starten; stirbt einer, endet der Container — dann startet ihn
# Kubernetes (oder compose) neu, statt dass ein halber Dienst weiterlaeuft.
set -uo pipefail
cd /opt/dienste || exit 1
# Mit MODELLE_LADEN=1 holt der Container fehlende Modelle selbst, vor dem Start
# der Dienste; scheitert das, endet er mit Klartext im Protokoll.
python3 modelle.py || exit 1
PORT=8020 python3 diarisierung.py &
PORT=8021 python3 asr.py &
wait -n
code=$?
echo "[kombi] ein Dienst ist beendet (Code ${code}), Container endet" >&2
# Alle uebrigen Hintergrundprozesse beenden; als Feld, nicht als Wortliste.
mapfile -t rest < <(jobs -p)
[ "${#rest[@]}" -gt 0 ] && kill "${rest[@]}" 2>/dev/null
exit "${code}"
