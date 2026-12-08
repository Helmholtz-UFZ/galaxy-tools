#!/bin/bash

set -euo pipefail

DB_VERSION="230"
DB_DIR="test-data/vcontact3_db"
DB_URL="https://zenodo.org/records/15598380/files/v230.tar.gz"

mkdir -p "${DB_DIR}"

if [ -s "${DB_DIR}/${DB_VERSION}.json" ] && \
   [ -d "${DB_DIR}/v${DB_VERSION}" ]; then
    echo "vCONTACT3 database ${DB_VERSION} already present"
else
    echo "Downloading vCONTACT3 database ${DB_VERSION}"
    wget -O "${DB_DIR}/v${DB_VERSION}.tar.gz" "${DB_URL}"
    tar -xzf "${DB_DIR}/v${DB_VERSION}.tar.gz" -C "${DB_DIR}"
    rm "${DB_DIR}/v${DB_VERSION}.tar.gz"
fi

test -s "${DB_DIR}/${DB_VERSION}.json"
test -d "${DB_DIR}/v${DB_VERSION}"
