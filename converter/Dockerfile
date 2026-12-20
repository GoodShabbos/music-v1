# PDF/MIDI -> MusicXML/MIDI converter. Cloudflare Containers need linux/amd64.
FROM --platform=linux/amd64 ubuntu:24.04

ARG AUDIVERIS_VERSION=5.11.0
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    XDG_CONFIG_HOME=/opt/config \
    TESSDATA_PREFIX=/opt/config/AudiverisLtd/audiveris/tessdata \
    JAVA_TOOL_OPTIONS=-Djava.awt.headless=true

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl python3 python3-venv fontconfig fonts-dejavu-core \
 && curl -fsSL -o /tmp/audiveris.deb \
      https://github.com/Audiveris/audiveris/releases/download/${AUDIVERIS_VERSION}/Audiveris-${AUDIVERIS_VERSION}-ubuntu24.04-x86_64.deb \
 && apt-get install -y --no-install-recommends /tmp/audiveris.deb \
 && mkdir -p "$TESSDATA_PREFIX" \
 && curl -fsSL -o "$TESSDATA_PREFIX/eng.traineddata" https://github.com/tesseract-ocr/tessdata/raw/main/eng.traineddata \
 && rm -rf /tmp/audiveris.deb /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN python3 -m venv /venv && /venv/bin/pip install --no-cache-dir -r requirements.txt
COPY pdf2score.py midi2xml.py server.py ./

RUN useradd --create-home app && chown -R app /opt/config
USER app
EXPOSE 8080
CMD ["/venv/bin/python", "server.py"]
