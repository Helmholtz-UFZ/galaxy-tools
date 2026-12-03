#!/usr/bin/env bash
# Run a validated OpenTOPAS bundle headlessly and package the transport outputs.
#
# Inputs are deliberately narrow: Galaxy controls the thread count and seed,
# while the bundle controls the physics. The script never deletes a directory
# supplied through an environment variable.

set -euo pipefail

BUNDLE=""
THREADS=""
SEED=""
HISTORIES=""
G4DATA_DIR=""
G4DATA_ARCHIVE=""
LOG_FILE="topas.log"
LOG_OUTPUT=""
TRANSPORT_ARCHIVE="transport.tgz"
TIMEOUT_SECONDS="0"

usage() {
    cat >&2 <<'EOF'
Usage: opentopas_run.sh --bundle FILE --threads N --seed N [options]

Options:
  --bundle FILE            validated TAR.GZ run bundle
  --threads N              Ts/NumberOfThreads override
  --seed N                 Ts/Seed override
  --histories N            optional override for every source
  --g4data DIR             Geant4 data directory (else TOPAS_G4_DATA_DIR)
  --g4data-archive FILE    TAR.GZ of Geant4 datasets to extract
  --log FILE               log file name inside the bundle (default: topas.log)
  --log-output FILE        copy the log to this path (for a Galaxy dataset)
  --transport FILE         output archive path (default: transport.tgz)
  --timeout SECONDS        hard wall-clock limit, 0 disables (default: 0)
  -h, --help               show this help
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --bundle) BUNDLE="${2:?missing value for --bundle}"; shift 2 ;;
        --threads) THREADS="${2:?missing value for --threads}"; shift 2 ;;
        --seed) SEED="${2:?missing value for --seed}"; shift 2 ;;
        --histories) HISTORIES="${2:?missing value for --histories}"; shift 2 ;;
        --g4data) G4DATA_DIR="${2:?missing value for --g4data}"; shift 2 ;;
        --g4data-archive) G4DATA_ARCHIVE="${2:?missing value for --g4data-archive}"; shift 2 ;;
        --log) LOG_FILE="${2:?missing value for --log}"; shift 2 ;;
        --log-output) LOG_OUTPUT="${2:?missing value for --log-output}"; shift 2 ;;
        --transport) TRANSPORT_ARCHIVE="${2:?missing value for --transport}"; shift 2 ;;
        --timeout) TIMEOUT_SECONDS="${2:?missing value for --timeout}"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "ERROR: unknown option: $1" >&2; usage; exit 2 ;;
    esac
done

if [ -z "$BUNDLE" ] || [ ! -f "$BUNDLE" ]; then
    echo "ERROR: --bundle must point to an existing TAR.GZ file" >&2
    exit 2
fi
if ! [[ "$THREADS" =~ ^[1-9][0-9]*$ ]]; then
    echo "ERROR: --threads must be a positive integer" >&2
    exit 2
fi
if ! [[ "$SEED" =~ ^[0-9]+$ ]]; then
    echo "ERROR: --seed must be a non-negative integer" >&2
    exit 2
fi
if [ -n "$HISTORIES" ] && ! [[ "$HISTORIES" =~ ^[1-9][0-9]*$ ]]; then
    echo "ERROR: --histories must be a positive integer" >&2
    exit 2
fi
if ! [[ "$TIMEOUT_SECONDS" =~ ^[0-9]+$ ]]; then
    echo "ERROR: --timeout must be a non-negative integer" >&2
    exit 2
fi
if [[ "$LOG_FILE" == */* ]]; then
    echo "ERROR: --log must be a plain file name, not a path" >&2
    exit 2
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: python3 is required inside the TOPAS container for safe bundle handling" >&2
    exit 2
fi

WORK_DIR="$(mktemp -d "${PWD}/topas-run.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT

# Safe archive extraction. The validator has already checked the bundle, but
# the run tool must not trust its input either.
python3 - "$BUNDLE" "$WORK_DIR/bundle" <<'PY'
import sys, tarfile, zipfile
from pathlib import Path, PurePosixPath

source = Path(sys.argv[1])
destination = Path(sys.argv[2])
destination.mkdir(parents=True, exist_ok=True)

def safe(name):
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or not path.parts or any(p in ("", ".", "..") for p in path.parts):
        raise SystemExit(f"unsafe archive member: {name!r}")
    return path

if zipfile.is_zipfile(source):
    with zipfile.ZipFile(source) as archive:
        for member in archive.infolist():
            path = safe(member.filename)
            if member.is_dir():
                (destination / path).mkdir(parents=True, exist_ok=True)
                continue
            target = destination.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as src, open(target, "wb") as dst:
                dst.write(src.read())
else:
    with tarfile.open(source, "r:*") as archive:
        for member in archive.getmembers():
            path = safe(member.name)
            if not (member.isfile() or member.isdir()):
                raise SystemExit(f"unsupported archive member: {member.name!r}")
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as src, open(target, "wb") as dst:
                    dst.write(src.read())
PY

BUNDLE_ROOT="$WORK_DIR/bundle"
# Strip a redundant single top-level directory.
mapfile -t ROOT_ENTRIES < <(find "$BUNDLE_ROOT" -mindepth 1 -maxdepth 1 -printf '%f\n' | sort)
if [ "${#ROOT_ENTRIES[@]}" -eq 1 ] && [ -d "$BUNDLE_ROOT/${ROOT_ENTRIES[0]}" ]; then
    BUNDLE_ROOT="$BUNDLE_ROOT/${ROOT_ENTRIES[0]}"
fi

TOP_FILE="$BUNDLE_ROOT/run.txt"
if [ ! -f "$TOP_FILE" ]; then
    mapfile -t TXT_FILES < <(find "$BUNDLE_ROOT" -mindepth 1 -maxdepth 1 -type f -name '*.txt' | sort)
    if [ "${#TXT_FILES[@]}" -ne 1 ]; then
        echo "ERROR: bundle must contain run.txt or one top-level .txt parameter file" >&2
        exit 2
    fi
    TOP_FILE="${TXT_FILES[0]}"
fi
TOP_NAME="$(basename "$TOP_FILE")"
if [[ "$TOP_NAME" =~ [[:space:]] ]]; then
    echo "ERROR: the top-level parameter file name must not contain whitespace" >&2
    exit 2
fi

# Locate Geant4 datasets. Explicit archive > explicit directory > environment >
# the conventional mount point used by the official container image.
if [ -n "$G4DATA_ARCHIVE" ]; then
    G4DATA_DIR="$WORK_DIR/g4data"
    mkdir -p "$G4DATA_DIR"
    python3 - "$G4DATA_ARCHIVE" "$G4DATA_DIR" <<'PY'
import sys, tarfile
from pathlib import Path, PurePosixPath
source, destination = Path(sys.argv[1]), Path(sys.argv[2])
with tarfile.open(source, "r:*") as archive:
    for member in archive.getmembers():
        path = PurePosixPath(member.name)
        if member.issym() or member.islnk() or path.is_absolute() or any(p in ("", ".", "..") for p in path.parts):
            raise SystemExit(f"refusing unsafe Geant4 data member: {member.name!r}")
        target = destination.joinpath(*path.parts)
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True)
        elif member.isfile():
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as src, open(target, "wb") as dst:
                dst.write(src.read())
PY
elif [ -z "$G4DATA_DIR" ]; then
    G4DATA_DIR="${TOPAS_G4_DATA_DIR:-/Applications/G4Data}"
fi
if [ ! -d "$G4DATA_DIR" ]; then
    echo "ERROR: Geant4 data directory not found: $G4DATA_DIR" >&2
    echo "Provide --g4data, --g4data-archive, TOPAS_G4_DATA_DIR, or mount /Applications/G4Data." >&2
    exit 2
fi
export TOPAS_G4_DATA_DIR="$G4DATA_DIR"

# Build a thin top-level parameter file that includes the bundle's own top file
# and applies the Galaxy-controlled overrides. This works whether the original
# parameters live in run.txt or in one of its include files.
WRAPPER="$BUNDLE_ROOT/galaxy_run.txt"
{
    echo "# Generated by the Galaxy opentopas_run tool. Do not edit."
    echo "includeFile = $TOP_NAME"
    echo "i:Ts/NumberOfThreads = $THREADS"
    echo "i:Ts/Seed = $SEED"
} > "$WRAPPER"

# Discover every source's NumberOfHistoriesInRun parameter and emit an absolute
# override in the wrapper. This is optional; the bundle remains authoritative
# when --histories is not supplied.
if [ -n "$HISTORIES" ]; then
    python3 - "$BUNDLE_ROOT" "$TOP_NAME" "$HISTORIES" "$WRAPPER" <<'PY'
import re, sys
from pathlib import Path
root, top_name, histories, wrapper = Path(sys.argv[1]), sys.argv[2], sys.argv[3], Path(sys.argv[4])
top = root / top_name
names, seen, stack = set(), set(), [top]
include_re = re.compile(r"^\s*includeFile\s*=\s*[\"']?([^\"'\s#]+)", re.IGNORECASE)
param_re = re.compile(r"^\s*[a-zA-Z]+\s*:\s*([^=\s]+)\s*=", re.IGNORECASE)
while stack:
    path = stack.pop().resolve()
    if path in seen or not path.is_file():
        continue
    seen.add(path)
    for line in path.read_text(errors="replace").splitlines():
        match = include_re.match(line)
        if match and match.group(1) != "TOPAS_Built_In_Defaults":
            stack.append((path.parent / match.group(1)).resolve())
        match = param_re.match(line)
        if match and match.group(1).lower().endswith("/numberofhistoriesinrun"):
            names.add(match.group(1))
lines = [line for line in wrapper.read_text().splitlines() if "/numberofhistoriesinrun" not in line.lower()]
for name in sorted(names):
    lines.append(f"i:{name} = {histories}")
wrapper.write_text("\n".join(lines) + "\n")
PY
fi

# Snapshot inputs so that only new or changed files are packaged.
python3 - "$BUNDLE_ROOT" "$WORK_DIR/before.json" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
state = {}
for path in root.rglob("*"):
    if path.is_file():
        stat = path.stat()
        state[path.relative_to(root).as_posix()] = [stat.st_size, stat.st_mtime_ns]
Path(sys.argv[2]).write_text(json.dumps(state))
PY

echo "Running TOPAS with $THREADS thread(s), seed $SEED" > "$BUNDLE_ROOT/$LOG_FILE"
echo "Geant4 data: $G4DATA_DIR" >> "$BUNDLE_ROOT/$LOG_FILE"
echo "Bundle: $BUNDLE" >> "$BUNDLE_ROOT/$LOG_FILE"

pushd "$BUNDLE_ROOT" >/dev/null
set +e
if [ "$TIMEOUT_SECONDS" -gt 0 ]; then
    timeout --signal=TERM "${TIMEOUT_SECONDS}s" topas galaxy_run.txt >> "$LOG_FILE" 2>&1
else
    topas galaxy_run.txt >> "$LOG_FILE" 2>&1
fi
EXIT_CODE=$?
set -e
popd >/dev/null

echo "TOPAS exit code: $EXIT_CODE" >> "$BUNDLE_ROOT/$LOG_FILE"

# Package new/changed files and the log. Always include the log even on failure.
python3 - "$BUNDLE_ROOT" "$WORK_DIR/before.json" "$TRANSPORT_ARCHIVE" "$LOG_FILE" <<'PY'
import json, sys, tarfile
from pathlib import Path
root, before_path, archive_path, log_name = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
before = json.loads(before_path.read_text())
selected = []
for path in root.rglob("*"):
    if not path.is_file():
        continue
    relative = path.relative_to(root).as_posix()
    if relative == "galaxy_run.txt" or relative == archive_path.name:
        continue
    stat = path.stat()
    old = before.get(relative)
    if relative == log_name or old is None or old[0] != stat.st_size or old[1] != stat.st_mtime_ns:
        selected.append(path)
with tarfile.open(archive_path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
    for path in sorted(selected):
        archive.add(path, arcname=path.relative_to(root).as_posix())
PY

if [ -n "$LOG_OUTPUT" ]; then
    cp "$BUNDLE_ROOT/$LOG_FILE" "$LOG_OUTPUT"
fi

if [ "$EXIT_CODE" -ne 0 ]; then
    echo "ERROR: TOPAS exited with code $EXIT_CODE; see $LOG_FILE" >&2
    tail -n 50 "$BUNDLE_ROOT/$LOG_FILE" >&2 || true
    exit "$EXIT_CODE"
fi

exit 0
