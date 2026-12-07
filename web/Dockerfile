# Oberflaeche: nur FastAPI, kein Modell, kein CUDA — laeuft auf jeder Architektur.
# Basis per Digest: ein Tag laesst sich verschieben, der Digest nicht.
# Dependabot hebt Tag und Digest gemeinsam an.
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 THEME=southbyte ABLAGE=/ablage \
    DIARISIERUNG_URL=http://kombi:8020 ASR_URL=http://kombi:8021

# Sicherheitsupdates aus Debian beim Bau, nicht erst mit dem naechsten
# Basis-Image (das per Digest feststeht und mit Wartezeit angehoben wird).
RUN apt-get update -qq && apt-get upgrade -y -qq && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
# Nur Pakete mit passender Pruefsumme, auch alle mittelbaren (requirements.in
# sagt, wie die Datei entsteht). Ein ungepinntes opentelemetry-api 1.46.0
# liess fastapi 0.165 am 04.12.2026 jede Anfrage mit 500 beantworten.
# pip danach wieder hinaus, samt dem Rad in ensurepip: zur Laufzeit braucht es
# niemand, und seine mitgebrachten Bibliotheken (msgpack, urllib3, setuptools)
# waren beim Probelauf v0.1.0-rc1 alle fuenf Python-Funde von Trivy.
# Nur fertige Wheels: nichts wird gebaut, also holt pip auch kein Bauwerkzeug
# ohne Pruefsumme nach.
RUN pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/requirements.txt \
 && pip uninstall -y -q pip \
 && rm -rf "$(python3 -c 'import ensurepip, pathlib; print(pathlib.Path(ensurepip.__file__).parent)')" /tmp/requirements.txt

# Welcher Stand laeuft: images.yml reicht Version und Commit hinein, die
# Fusszeile zeigt beides. Von Hand gebaut steht dort "lokal".
ARG VERSION=lokal
ARG COMMIT=
ENV TRANSKRIPT_VERSION=${VERSION} TRANSKRIPT_COMMIT=${COMMIT}

COPY app.py /opt/web/app.py
COPY statisch /opt/web/statisch
COPY themes /opt/web/themes

# Ohne root: die Oberflaeche braucht nur ihren Ablageordner. Unter Kubernetes
# erzwingt runAsNonRoot dasselbe.
RUN useradd --system --uid 10001 --no-create-home transkript \
 && mkdir -p /ablage && chown 10001:10001 /ablage
USER 10001

WORKDIR /opt/web
EXPOSE 8030
CMD ["python3", "app.py"]
