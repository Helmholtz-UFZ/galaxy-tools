#!/usr/bin/env bash
# Run the OpenTOPAS report with the interpreter that provides matplotlib.
#
# On a normal Galaxy installation, the tool's conda/container environment sets
# TOPAS_REPORT_PYTHON or simply leaves it unset; then `python3` is correct.
# In the local showcase service, the Galaxy job wrapper activates Galaxy's own
# virtualenv, which would otherwise shadow the report environment. The service
# job destination sets TOPAS_REPORT_PYTHON to galaxy/.venv-report/bin/python.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${TOPAS_REPORT_PYTHON:-python3}"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "ERROR: report Python interpreter not found: $PYTHON" >&2
    exit 2
fi

exec "$PYTHON" "$HERE/opentopas_report.py" "$@"
