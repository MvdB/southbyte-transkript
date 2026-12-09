# MCP-Server ueber stdio: nur Python, das MCP-SDK und httpx. Eigenes Image,
# damit die Abhaengigkeiten des SDK nicht im Web-Container liegen.
# Basis per Digest, dieselbe wie die Oberflaeche; Dependabot hebt Tag und
# Digest gemeinsam an.
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 AUFNAHMEN=/aufnahmen PROTOKOLLE=/protokolle

RUN apt-get update -qq && apt-get upgrade -y -qq && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
# Wie in der Oberflaeche: nur fertige Wheels mit passender Pruefsumme, pip
# danach wieder hinaus.
RUN pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/requirements.txt \
 && pip uninstall -y -q pip \
 && rm -rf "$(python3 -c 'import ensurepip, pathlib; print(pathlib.Path(ensurepip.__file__).parent)')" /tmp/requirements.txt

ARG VERSION=lokal
ARG COMMIT=
ENV TRANSKRIPT_VERSION=${VERSION} TRANSKRIPT_COMMIT=${COMMIT}

COPY transkript_mcp.py /opt/mcp/transkript_mcp.py

RUN useradd --system --uid 10001 --no-create-home transkript
USER 10001

WORKDIR /opt/mcp
CMD ["python3", "transkript_mcp.py"]
