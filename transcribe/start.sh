#!/usr/bin/env bash
# vLLM mit Nemotron-3.5-Transcribe (nur im Container erreichbar) und davor der
# Adapter fuer die Oberflaeche. Stirbt einer, endet der Container.
#
# Die Startwerte sind die der Modellkarte (Abschnitt "Start the Server"); ein
# Rezept auf recipes.vllm.ai gibt es nicht. Abweichungen: Speicheranteil 0,35
# statt 0,85 und 8 statt 64 parallele Anfragen, weil sich der GB10 seinen
# Speicher mit dem Rest der Maschine teilt. vLLM 0.33.0, weil das Plugin aus
# NeMo Speech diese Fassung unterstuetzt; unter 0.34.0 kommen keine Zeitstempel.
set -uo pipefail
vllm serve "${TRANSCRIBE_MODELL:-/modelle/nvidia--NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-NVFP4}" \
  --host 127.0.0.1 --port 8000 --served-model-name transcribe \
  --dtype bfloat16 --kv-cache-dtype fp8 --gpu-memory-utilization "${GPU_ANTEIL:-0.35}" \
  --max-model-len 65536 --max-num-batched-tokens 4096 --max-num-seqs 8 \
  --enable-chunked-prefill --no-enable-prefix-caching \
  --use-replayssm --mamba-backend flashinfer --mamba-cache-mode none \
  --mm-processor-cache-gb 0 --no-async-scheduling \
  --limit-mm-per-prompt '{"audio":{"count":1,"length":57600000}}' \
  --speculative-config '{"method":"mtp","num_speculative_tokens":8}' \
  --reasoning-parser nemotron_v3 --trust-request-mm-kwargs \
  --middleware nemo.collections.speechlm2.vllm.salm.ctc_serving.ctc_timestamp_middleware &
cd /opt/dienste || exit 1
PORT=8020 python3 dienst.py &
wait -n
code=$?
echo "[transcribe] ein Dienst ist beendet (Code ${code}), Container endet" >&2
mapfile -t rest < <(jobs -p)
[ "${#rest[@]}" -gt 0 ] && kill "${rest[@]}" 2>/dev/null
exit "${code}"
