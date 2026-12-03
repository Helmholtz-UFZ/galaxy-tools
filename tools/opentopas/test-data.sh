#!/usr/bin/env bash
# Download the compact Geant4 11.4.2 data set needed by the OpenTOPAS run test.
# The generated archive is intentionally not committed; it is created by CI.
set -euo pipefail

cd "$(dirname "$0")"

ARCHIVE="test-data/G4Data.tgz"
DATA_DIR="test-data/G4Data"

if [ -f "$ARCHIVE" ]; then
    echo "Using existing $ARCHIVE"
    exit 0
fi

mkdir -p "$DATA_DIR"
cd "$DATA_DIR"

for dataset in \
    G4EMLOW.8.8 \
    G4PARTICLEXS.4.2 \
    G4ENSDFSTATE.3.0 \
    G4SAIDDATA.2.0 \
    G4PII.1.3
do
    echo "Downloading $dataset"
    wget -q -O "${dataset}.tar.gz" \
        "https://geant4-data.web.cern.ch/geant4-data/datasets/${dataset}.tar.gz"
    tar -xzf "${dataset}.tar.gz"
    rm -f "${dataset}.tar.gz"
done

cd ..
tar -czf G4Data.tgz -C G4Data \
    G4EMLOW8.8 G4PARTICLEXS4.2 G4ENSDFSTATE3.0 G4SAIDDATA2.0 G4PII1.3
echo "Created $ARCHIVE"
