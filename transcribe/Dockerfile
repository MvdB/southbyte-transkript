# Weg B: Nemotron-3.5-Transcribe allein, Sprecher und Text in einem Durchgang.
#
# vLLM (Apache-2.0) mit NeMo Speech fuer das Plugin nemo_speechlm und die
# Zeitstempel-Middleware, davor der Adapter mit denselben Schnittstellen wie
# Weg A. Gebaut wird nur lokal: das Image ist rund 27 GB gross, zu gross fuer
# GitHubs Runner. Laeuft nur auf Blackwell-GPUs (FP4-Gewichte).
#
#   docker compose -f compose.yaml -f compose.transcribe.yaml up -d --build
FROM vllm/vllm-openai:v0.34.0@sha256:20fdb089454afbb324efa4110a2c025ff7b27cc1a086e07aa580b18df8ad1ce1

ENV VLLM_PLUGINS=nemo_speechlm VLLM_USE_V2_MODEL_RUNNER=0 \
    VLLM_MAX_AUDIO_DECODE_DURATION_S=3600 VLLM_MAX_AUDIO_CLIP_FILESIZE_MB=180 \
    VLLM_NO_USAGE_STATS=1 DO_NOT_TRACK=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# Nur, was zum vLLM-Image dazukommt, jedes Paket mit Pruefsumme (siehe
# requirements.in). NeMo und antlr4 baut setuptools aus dem Image.
COPY transcribe/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes --no-deps --no-build-isolation -r /tmp/requirements.txt \
 && rm -rf /tmp/requirements.txt /root/.cache \
 && python3 -c "import nemo.collections.speechlm2.vllm.salm.ctc_serving; print('middleware ok')"

COPY kombi/audio.py transcribe/dienst.py /opt/dienste/
COPY transcribe/start.sh /opt/start.sh

RUN useradd --uid 10001 --create-home --home-dir /home/transkript transkript
USER 10001
ENV HOME=/home/transkript
EXPOSE 8020
ENTRYPOINT []
CMD ["bash", "/opt/start.sh"]
