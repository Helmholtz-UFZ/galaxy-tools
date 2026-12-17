#!/usr/bin/env python3
"""Download Geant4 datasets for OpenTOPAS and emit Galaxy data-manager JSON."""

import argparse
import json
import shutil
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = "https://cern.ch/geant4-data/datasets"


def read_entries(urls_file: Path) -> list[str]:
    if not urls_file.is_file():
        raise SystemExit(f"dataset manifest not found: {urls_file}")
    return [
        line.strip()
        for line in urls_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def extract_archive(archive: Path, output_dir: Path) -> None:
    with tarfile.open(archive, "r:*") as tar:
        try:
            tar.extractall(output_dir, filter="data")
        except TypeError:
            tar.extractall(output_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--output-json", required=True, type=Path)
    parser.add_argument("--base-url", default=BASE_URL)
    parser.add_argument("--urls-file", type=Path)
    args = parser.parse_args()

    urls_file = args.urls_file or Path(__file__).with_name(f"g4data_urls-{args.version}.txt")
    entries = read_entries(urls_file)
    if not entries:
        raise SystemExit("dataset list is empty")
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    base_url = args.base_url.rstrip("/")

    with tempfile.TemporaryDirectory() as tmp:
        for entry in entries:
            if "://" in entry:
                url = entry
                filename = Path(urllib.parse.urlparse(url).path).name
            else:
                filename = f"{entry}.tar.gz"
                url = f"{base_url}/{filename}"
            archive = Path(tmp) / filename
            print(f"Downloading {url}", flush=True)
            with urllib.request.urlopen(url) as response, archive.open("wb") as handle:
                shutil.copyfileobj(response, handle)
            print(f"Extracting {filename}", flush=True)
            extract_archive(archive, output_dir)

    if not any(output_dir.iterdir()):
        raise SystemExit("no Geant4 data was extracted")
    data = {
        "data_tables": {
            "opentopas_g4data": [
                {
                    "value": args.version,
                    "name": f"Geant4 {args.version} data",
                    "version": args.version,
                    "path": str(output_dir),
                }
            ]
        }
    }
    args.output_json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(
        f"Installed Geant4 {args.version} data ({len(entries)} datasets) in {output_dir}",
        flush=True,
    )


if __name__ == "__main__":
    main()
