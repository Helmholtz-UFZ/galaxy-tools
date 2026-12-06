#!/bin/bash

# The reference data is too large for CI, so the tests in eukcc_single.xml stay commented out.
# This script fetches the database and reproduces the numbers asserted there.

set -e

db_version=1.2
bin=test-data/10000_lines_GCA_903798045.1_TARA_EukCC_1_genomic.fna

mkdir -p test-data/ref
cd test-data/ref
if [ ! -d "eukcc2_db_ver_${db_version}" ]; then
    wget "http://ftp.ebi.ac.uk/pub/databases/metagenomics/eukcc/eukcc2_db_ver_${db_version}.tar.gz"
    tar -xvf "eukcc2_db_ver_${db_version}.tar.gz"
    rm "eukcc2_db_ver_${db_version}.tar.gz"
fi
cd ../..

# the commented tests use the default --clade base
rm -rf test-data/out
eukcc single \
    --out test-data/out \
    --db "test-data/ref/eukcc2_db_ver_${db_version}" \
    --extra \
    "$bin"

# counts as asserted in the commented tests; the wrapper removes the header line
tail -n +2 test-data/out/eukcc.tsv
gzip -d -c test-data/out/scmg_marker_table.csv.gz | tail -n +2 | wc -l
