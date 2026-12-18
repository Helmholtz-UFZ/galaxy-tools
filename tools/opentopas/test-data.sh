#!/usr/bin/env bash
# Download the compact Geant4 11.4.2 subset used only by the opentopas tool
# test in CI. Production installations use data_manager_opentopas_g4data,
# which downloads the complete Geant4 11.4.2 dataset collection and registers
# it in the opentopas_g4data data table.
set -euo pipefail
cd "$(dirname "$0")"

DATA="test-data/G4Data"
mkdir -p "$DATA"

for entry in \
    G4EMLOW8.8:G4EMLOW.8.8 \
    G4PARTICLEXS4.2:G4PARTICLEXS.4.2 \
    G4ENSDFSTATE3.0:G4ENSDFSTATE.3.0 \
    G4SAIDDATA2.0:G4SAIDDATA.2.0 \
    G4PII1.3:G4PII.1.3
do
    dir="${entry%%:*}"
    archive="${entry##*:}"
    if [ -d "$DATA/$dir" ]; then
        echo "Have $dir"
        continue
    fi
    echo "Downloading $archive"
    wget -q -O "$DATA/$archive.tar.gz" \
        "https://geant4-data.web.cern.ch/geant4-data/datasets/${archive}.tar.gz"
    tar -xzf "$DATA/$archive.tar.gz" -C "$DATA"
    rm -f "$DATA/$archive.tar.gz"
done
