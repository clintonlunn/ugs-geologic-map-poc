FROM ubuntu:24.04

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-mapnik \
    wget \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install pmtiles CLI
ARG TARGETARCH
RUN ARCH=$([ "$TARGETARCH" = "arm64" ] && echo "arm64" || echo "x86_64") && \
    wget -qO- "https://github.com/protomaps/go-pmtiles/releases/download/v1.22.5/go-pmtiles_1.22.5_Linux_${ARCH}.tar.gz" \
    | tar -xz -C /usr/local/bin/ pmtiles && \
    chmod +x /usr/local/bin/pmtiles

WORKDIR /work
