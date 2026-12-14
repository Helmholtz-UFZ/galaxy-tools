#!/bin/bash
# Download the PhaBOX reference database and the example contigs used by the
# tool tests. Both are too large for the repository and are only fetched when
# the tools are tested (locally or in CI). Re-running the script is cheap: it
# skips everything that is already present.
set -euo pipefail

DB_VERSION="2_2"
DB_DIR="test-data/phabox_db_v${DB_VERSION}"
DB_URL="https://github.com/KennthShang/PhaBOX/releases/download/v2/phabox_db_v${DB_VERSION}.zip"
CONTIGS="test-data/example_contigs.fa"
CONTIGS_URL="https://github.com/KennthShang/PhaBOX/releases/download/v2/example_contigs.fa"

fetch() {
    if command -v wget >/dev/null 2>&1; then
        wget -q -O "$2" "$1"
    else
        curl -sSL -o "$2" "$1"
    fi
}

if [ -d "${DB_DIR}" ]; then
    echo "${DB_DIR} already present"
else
    fetch "${DB_URL}" "phabox_db_v${DB_VERSION}.zip"
    unzip -q "phabox_db_v${DB_VERSION}.zip"
    rm "phabox_db_v${DB_VERSION}.zip"
    mv "phabox_db_v${DB_VERSION}" test-data/
fi

if [ -s "${CONTIGS}" ]; then
    echo "${CONTIGS} already present"
else
    fetch "${CONTIGS_URL}" "${CONTIGS}"
fi
