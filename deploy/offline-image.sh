#!/usr/bin/env bash
# Build the image on a machine with internet access and save it as one file for a server without it.
# Usage: deploy/offline-image.sh [version]
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${1:-$(git describe --tags --always 2>/dev/null || date +%Y%m%d)}"
# Networks that inspect TLS: PIP_CA_FILE=/path/to/corporate-ca.pem deploy/offline-image.sh
SECRET=()
if [ -n "${PIP_CA_FILE:-}" ]; then SECRET=(--secret "id=pip_ca,src=${PIP_CA_FILE}"); fi
docker build "${SECRET[@]}" -t "cdp-champion-selection:${VERSION}" .
docker save "cdp-champion-selection:${VERSION}" | gzip > "cdp-champion-selection-${VERSION}.tar.gz"
sha256sum "cdp-champion-selection-${VERSION}.tar.gz" > "cdp-champion-selection-${VERSION}.tar.gz.sha256"
echo "Copy cdp-champion-selection-${VERSION}.tar.gz (and the .sha256 file) to the server, then run:"
echo "  sha256sum -c cdp-champion-selection-${VERSION}.tar.gz.sha256 && docker load -i cdp-champion-selection-${VERSION}.tar.gz"
echo "  CDP_VERSION=${VERSION} docker compose up -d --no-build"
