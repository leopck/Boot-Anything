# Boot-Anything for Linux servers. 7zip and samba are for Windows, openssl is for Secure Boot. It must share the host's network: see compose.yaml.
FROM python:3.13-slim-trixie

RUN apt-get update \
    && apt-get install -y --no-install-recommends 7zip ca-certificates dnsmasq-base iproute2 libarchive-tools \
        openssl samba \
    && rm -rf /var/lib/apt/lists/*

# The registry of MCP servers asks for this name.
LABEL io.modelcontextprotocol.server.name="io.github.leopck/boot-anything"

WORKDIR /app
COPY LICENSE ./
COPY bootanything ./bootanything
# Check imports on each target architecture. dnsmasq and Samba traverse /data as nobody.
RUN python -m compileall -q bootanything && python -m bootanything --version \
    && install -d -m 0755 /data

ENV BOOT_ANYTHING_CONTAINER=1 \
    BOOT_ANYTHING_DATA=/data \
    PYTHONUNBUFFERED=1
VOLUME /data

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "import os, urllib.request as r; r.urlopen('http://127.0.0.1:' + os.environ.get('BOOT_ANYTHING_PORT', '8080') + '/health', timeout=4)"]

CMD ["python", "-m", "bootanything"]
