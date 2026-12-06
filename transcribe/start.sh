#!/usr/bin/env bash
# vLLM mit Nemotron-3.5-Transcribe (nur im Container erreichbar) und davor der
# Adapter fuer die Oberflaeche. Stirbt einer, endet der Container.
#
# Die Startwerte folgen der Modellkarte. Es gibt kein Rezept auf
# recipes.vllm.ai; die Abweichungen fuer den GB10 stammen aus dem GB10-Rezept
# des Rueckgrats Nemotron-3.5-Lightning: MoE ueber Marlin (keine native
# FP4-Rechnung), KV-Cache fp8. Der FlashInfer-Mamba-Kernel scheitert mit dem
# NeMo-Plugin an einem fp32-Gewicht, deshalb der Standardkernel.
set -uo pipefail
vllm serve "${TRANSCRIBE_MODELL:-/modelle/nvidia--NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-NVFP4}" \
  --host 127.0.0.1 --port 8000 --served-model-name transcribe \
  --dtype bfloat16 --kv-cache-dtype fp8 --gpu-memory-utilization "${GPU_ANTEIL:-0.35}" \
  --max-model-len 65536 --max-num-seqs 4 --max-num-batched-tokens 16384 \
  --enable-chunked-prefill --no-enable-prefix-caching --mm-processor-cache-gb 0 \
  --limit-mm-per-prompt '{"audio":{"count":1,"length":57600000}}' \
  --moe-backend marlin --mamba-cache-mode none --reasoning-parser nemotron_v3 \
  --trust-request-mm-kwargs \
  --middleware nemo.collections.speechlm2.vllm.salm.ctc_serving.ctc_timestamp_middleware &
cd /opt/dienste || exit 1
PORT=8020 python3 dienst.py &
wait -n
code=$?
echo "[transcribe] ein Dienst ist beendet (Code ${code}), Container endet" >&2
mapfile -t rest < <(jobs -p)
[ "${#rest[@]}" -gt 0 ] && kill "${rest[@]}" 2>/dev/null
exit "${code}"
