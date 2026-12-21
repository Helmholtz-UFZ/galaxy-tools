#!/bin/bash

# The reference database is 2.5 GB, so the tests in end_to_end.xml stay commented out.
# This script fetches and prepares the database like the data manager does, runs the tool on
# the test fixture and prints the counts asserted in the commented tests.

set -e

db_version=1.5
db_dir=test-data/checkv-db-v${db_version}

if [ ! -f "${db_dir}/genome_db/checkv_reps.dmnd" ]; then
    wget "https://portal.nersc.gov/CheckV/checkv-db-v${db_version}.tar.gz"
    tar -zxvf "checkv-db-v${db_version}.tar.gz"
    rm "checkv-db-v${db_version}.tar.gz"
    diamond makedb --in "${db_dir}/genome_db/checkv_reps.faa" --db "${db_dir}/genome_db/checkv_reps"
fi

rm -rf test-data/out
checkv end_to_end \
    test-data/test_sequences.fna \
    test-data/out \
    -d "${db_dir}" \
    --remove_tmp \
    -t 4

for tsv in quality_summary complete_genomes completeness contamination; do
    file="test-data/out/${tsv}.tsv"
    printf '%s: %s lines, %s columns\n' "${tsv}" "$(wc -l < "${file}")" "$(head -n 1 "${file}" | awk -F'\t' '{print NF}')"
done
printf 'viruses: %s sequences\n' "$(grep -c '^>' test-data/out/viruses.fna)"
printf 'proviruses: %s sequences\n' "$(grep -c '^>' test-data/out/proviruses.fna)"
