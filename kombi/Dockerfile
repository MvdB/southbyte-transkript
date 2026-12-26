# Kombi-Image: Diarisierung (Nemotron-3-Diarization) und Transkript
# (Reson8/Rumble-2-Flash) in EINEM Container, gedacht fuer ein einzelnes
# GPU-Haeppchen, etwa eine MIG-Instanz unter Kubernetes.
#
# Basis ist ein schlichtes Python-Image, torch und die CUDA-Laufzeit kommen als
# NVIDIA-Pakete von PyPI, unter deren eigenen Lizenzen. Die NGC-Container
# (nvcr.io/nvidia/pytorch) stehen unter einer Lizenz, die eine oeffentliche
# Weitergabe nicht erlaubt.
#
# Basis per Digest; Dependabot hebt Tag und Digest gemeinsam an, aber nicht
# ueber Python 3.13 hinaus (siehe .github/dependabot.yml).
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MODELL=/modelle/nvidia--Nemotron-3-Diarization/Nemotron-3-Diarization.nemo \
    RUMBLE_MODELL=/modelle/Reson8--Rumble-2-Flash \
    GERAET=cuda THREADS=8

# gcc bleibt im Image: die Diarisierung kompiliert zur Laufzeit einen
# Attention-Kernel (torch.compile/Triton), ohne C-Compiler bricht sie ab.
RUN apt-get update -qq && apt-get upgrade -y -qq \
 && apt-get install -y -qq --no-install-recommends libsndfile1 ffmpeg gcc libc6-dev \
 && rm -rf /var/lib/apt/lists/*

# Jedes Paket mit Pruefsumme aus requirements.txt. Aus Quellen gebaut werden nur
# NeMo und antlr4-python3-runtime, beide mit setuptools. Das kommt deshalb
# zuerst, ebenfalls mit Pruefsumme, und der Bau nutzt es statt ungeprueft eine
# eigene Bauumgebung aus dem Netz zu holen (--no-build-isolation).
# wandb kommt mit NeMo und protokolliert Trainingslaeufe; hier laedt es niemand.
# Seine mitgelieferten Programme gehen gleich wieder hinaus: in wandb-core (Go)
# fand Trivy vor v0.3.1 sechs Luecken der Stufe HIGH.
COPY requirements.txt /tmp/requirements.txt
RUN awk '/^setuptools==/ {p = 1} p && /^ *#/ {exit} p' /tmp/requirements.txt > /tmp/bau.txt \
 && pip install --no-cache-dir --require-hashes --no-deps -r /tmp/bau.txt \
 && pip install --no-cache-dir --require-hashes --no-build-isolation -r /tmp/requirements.txt \
 && python3 -c "import importlib.util, pathlib, shutil; shutil.rmtree(pathlib.Path(importlib.util.find_spec('wandb').origin).parent / 'bin')" \
 && rm -rf /tmp/bau.txt /tmp/requirements.txt /root/.cache
# pip danach wieder hinaus, samt dem Rad in ensurepip: zur Laufzeit braucht es
# niemand, und die Bibliotheken in pips eigenem Buendel (msgpack, urllib3,
# setuptools) waren beim Probelauf v0.1.0-rc1 fuenf der neun Trivy-Funde.
RUN pip uninstall -y -q pip \
 && rm -rf "$(python3 -c 'import ensurepip, pathlib; print(pathlib.Path(ensurepip.__file__).parent)')"
RUN python3 -c "import torch; assert torch.version.cuda, 'torch ohne CUDA'; print('torch', torch.__version__, 'cuda', torch.version.cuda, torch.cuda.get_arch_list())" \
 && python3 -c "from nemo.collections.asr.models import SortformerEncLabelModel; print('diarisierung ok')" \
 && python3 -c "from transformers import AutoModelForMultimodalLM; import transformers; print('rumble ok', transformers.__version__)"

COPY audio.py diarisierung.py asr.py modelle.py /opt/dienste/
COPY start.sh /opt/start.sh

# Ohne root. NeMo, torch und transformers legen Caches unter $HOME an.
RUN useradd --uid 10001 --create-home --home-dir /home/transkript transkript
USER 10001
ENV HOME=/home/transkript
EXPOSE 8020 8021
CMD ["bash", "/opt/start.sh"]
