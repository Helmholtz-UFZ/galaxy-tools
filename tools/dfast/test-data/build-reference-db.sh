#!/usr/bin/env bash
#
# Rebuild the committed DFAST reference database used by the tool tests.
#
# THIS SCRIPT IS NOT RUN BY CI. It exists so the committed test database
# (test-data/db/protein/) can be regenerated and reviewed, e.g. when a new
# dfast_core_db release is published or when the test genome changes.
#
# Why the database is committed instead of downloaded during the tests:
#   Galaxy mounts the tool and its data tables read-only, so dfast cannot
#   build a missing BLAST index at runtime (dfc/utils/reffile_util.py:22
#   runs makeblastdb when DFAST-default.pin is absent). The index therefore
#   has to ship pre-built with the tool. The clipboard "test-data.sh"
#   convention is not used here because it would re-download a 246 MB BLAST
#   tarball and the 82 MB full protein release on every CI run.
#
# Why the reference is a 248 protein subset of DFAST-Hpylori:
#   The full Hpylori release is 487 kB compressed / 984 kB extracted and its
#   BLAST index roughly triples that. Pruning to the proteins that the test
#   genome actually hits (blastp, E <= 10) shrinks the committed data to
#   ~295 kB while keeping the annotation results identical to a full
#   database run; only the E-value strings reported in the GFF differ.
#   Not pruned further on purpose: with fewer proteins each query has
#   essentially a single hit, so best-hit selection stops being exercised.
#
# Licence: the reference data of nigyta/dfast_core_db is published under CC BY 4.0
# (https://github.com/nigyta/dfast_core_db); the committed subset keeps that licence and
# has to keep the attribution.
#
# Versions: the index is built with NCBI BLAST 2.16.0 on purpose, the oldest
# BLAST that is expected to read it, so that newer BLAST releases in the
# Galaxy container can still use the database (verified with 2.17.0).
# Pass BLAST_BIN=/path/to/blast/bin to reuse a local BLAST, the script
# downloads the pinned NCBI BLAST build when it cannot find that version.
# Record the versions used when you regenerate the data in a commit message.
# Note that BLAST stores the input file name and a build timestamp in the
# .pjs/.pin metadata, so re-running this script produces binary diffs for
# those two files even when nothing else changed.
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# dfast_core_db release the reference comes from.
RELEASE="2026.11.29"
BASE_URL="https://github.com/nigyta/dfast_core_db/releases/download/${RELEASE}"
ASSET="DFAST-Hpylori.ref.gz"
SHA256="df7611dc2e62d9c45594ff62654c9a9872ad5f12a7a995ebc65f3ef054dfa211"

# dfast hardcodes @@DB_ROOT@@/protein/DFAST-default.ref, so the Hpylori
# reference has to be renamed on the way in.
DB_NAME="DFAST-default"
DB_DIR="${HERE}/db/protein"

# blastp query set: the proteins dfast predicts for test-data/test.genome.fna
# with the full database (locus tag prefix LOCUS, --no_hmm --no_cdd).
QUERY="${HERE}/prune_query.faa"

# Keep every subject hit at this E-value; see the note above on why this is
# deliberately more than "the few proteins that end up in the output".
KEEP_EVALUE=10
# Fail loudly if the reference or the pruning result changes out of range.
MIN_PROTEINS=200

BLAST_VERSION="2.16.0"
BLAST_ROOT="ncbi-blast-${BLAST_VERSION}+"
BLAST_URL="https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/${BLAST_VERSION}/${BLAST_ROOT}-x64-linux.tar.gz"

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT
log() { printf '==> %s\n' "$*"; }

log "Downloading reference ${ASSET} (release ${RELEASE})"
curl -fsSL -o "${WORK}/${ASSET}" "${BASE_URL}/${ASSET}"
curl -fsSL -o "${WORK}/SHA256SUMS" "${BASE_URL}/SHA256SUMS"
( cd "${WORK}" && grep " ${ASSET}\$" SHA256SUMS | sha256sum -c - ) \
    || { log "checksum mismatch for ${ASSET}, expected ${SHA256}"; exit 1; }
gzip -dc "${WORK}/${ASSET}" > "${WORK}/full.ref"

# makeblastdb is used to find the proteins the test genome hits and to build
# the index, so its version decides the committed file set. Use BLAST_BIN if
# you have a matching installation, otherwise fetch the pinned NCBI build.
if [ -n "${BLAST_BIN:-}" ]; then
    BIN_DIR="${BLAST_BIN}"
elif command -v makeblastdb > /dev/null 2>&1 \
    && makeblastdb -version 2> /dev/null | head -1 | grep -q "${BLAST_VERSION}+"; then
    BIN_DIR="$(dirname "$(command -v makeblastdb)")"
else
    log "No makeblastdb ${BLAST_VERSION}+ in PATH, fetching NCBI BLAST ${BLAST_VERSION}"
    curl -fsSL -o "${WORK}/blast.tar.gz" "${BLAST_URL}"
    tar xzf "${WORK}/blast.tar.gz" -C "${WORK}"
    BIN_DIR="${WORK}/${BLAST_ROOT}/bin"
fi
# The static NCBI build needs libgomp (OpenMP); conda/conda-forge ships it.
export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}:${CONDA_PREFIX:-}/lib"
log "Using $( "${BIN_DIR}/makeblastdb" -version 2>&1 | head -1)"

# dfast reads the reference into a dict keyed by protein id, so the FASTA used
# for the index must contain each id once (the upstream file has a duplicate
# id, which also makes "makeblastdb -parse_seqids" fail - hence no
# -parse_seqids here).
ref_to_fasta() {  # ref_to_fasta <in.ref> <out.faa>
    python3 - "$1" "$2" << 'EOF'
import sys

ref, faa = sys.argv[1], sys.argv[2]
proteins = {}
with open(ref) as handle:
    for line in handle:
        if line.startswith("#"):
            continue
        fields = line.rstrip("\n").split("\t")
        if len(fields) < 8 or not fields[7] or fields[7] == "_":
            continue
        proteins[fields[0]] = fields[7]
with open(faa, "w") as out:
    for name, sequence in proteins.items():
        out.write(">{}\n{}\n".format(name, sequence))
print("  {} sequences".format(len(proteins)))
EOF
}

log "Indexing the full reference"
ref_to_fasta "${WORK}/full.ref" "${WORK}/full.faa"
(
    cd "${WORK}"
    "${BIN_DIR}/makeblastdb" -dbtype prot -in full.faa -out full -hash_index > /dev/null
)

log "Finding the proteins ${QUERY##*/} hits at E <= ${KEEP_EVALUE}"
"${BIN_DIR}/blastp" -query "${QUERY}" -db "${WORK}/full" \
    -outfmt '6 sseqid evalue' -evalue "${KEEP_EVALUE}" \
    -max_target_seqs 5000 -num_threads "${CPU:-4}" > "${WORK}/hits.tsv"

log "Pruning the reference"
python3 - "${WORK}/full.ref" "${WORK}/hits.tsv" "${WORK}/${DB_NAME}.ref" \
    "${MIN_PROTEINS}" "${KEEP_EVALUE}" << 'EOF'
import sys

ref, hits, out_ref, min_proteins, keep_evalue = sys.argv[1:6]
min_proteins = int(min_proteins)
keep_evalue = float(keep_evalue)

# -parse_seqids is not used, so ids are bare in both places; strip any
# formatted id ("sp|P12345|NAME") just in case a future build adds it.
keep = set()
with open(hits) as handle:
    for line in handle:
        subject, evalue = line.split()[:2]
        if float(evalue) <= keep_evalue:
            keep.add(subject.split("|")[1] if "|" in subject else subject)
if not keep:
    sys.exit("no hits found - refusing to write an empty reference")

header, rows = [], []
with open(ref) as handle:
    for line in handle:
        if line.startswith("#"):
            header.append(line)
        elif line.rstrip("\n").split("\t")[0] in keep:
            rows.append(line)
if len(rows) < min_proteins:
    sys.exit(
        "only {} proteins kept, expected at least {} - re-check the release "
        "and the query set before committing".format(len(rows), min_proteins)
    )
with open(out_ref, "w") as out:
    out.writelines(header + rows)
print("  kept {} of {} reference proteins".format(len(rows), len(keep)))
EOF

log "Indexing the pruned reference with BLAST ${BLAST_VERSION}"
ref_to_fasta "${WORK}/${DB_NAME}.ref" "${WORK}/${DB_NAME}.faa"
(
    cd "${WORK}"
    "${BIN_DIR}/makeblastdb" -dbtype prot -in "${DB_NAME}.faa" \
        -out "${DB_NAME}" -hash_index > /dev/null
)

# The .faa is a dfast intermediate that only the index build needs; it is not
# committed, dfast does not read it and the tools cannot write one.
log "Installing into ${DB_DIR#"${HERE}/"}"
mkdir -p "${DB_DIR}"
rm -f "${DB_DIR}"/*
cp "${WORK}/${DB_NAME}.ref" "${WORK}/${DB_NAME}".p* "${DB_DIR}/"
chmod 644 "${DB_DIR}"/*

log "Done. Commit the result together with the versions you used:"
du -sb "${DB_DIR}" | awk '{printf "  %d bytes total\n", $1}'
ls -l "${DB_DIR}" | awk 'NR > 1 {printf "  %-32s %8d\n", $9, $5}'
