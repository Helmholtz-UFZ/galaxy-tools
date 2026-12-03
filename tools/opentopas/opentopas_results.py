#!/usr/bin/env python3
"""Debundle an OpenTOPAS transport archive into Galaxy datasets and metadata.

Input is the TAR.GZ produced by ``opentopas_run``. The tool writes:

* ``results/``                  individual datasets discovered by Galaxy
* ``summary.csv``               one row per result file
* ``manifest.json``             provenance and checksums
* ``topas.log``                 the captured TOPAS log
* ``results.tgz``               optional, opt-in download archive
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

MAX_FILES = 200_000
MAX_UNCOMPRESSED = 50 * 1024**3
METADATA_NAMES = {"topas.log", "manifest.json", "summary.csv", "results.tgz"}


class ResultsError(Exception):
    pass


def _safe_member_path(name: str) -> PurePosixPath:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or not path.parts:
        raise ResultsError(f"archive contains an absolute or empty path: {name!r}")
    if any(part in ("", ".", "..") for part in path.parts):
        raise ResultsError(f"archive contains an unsafe path: {name!r}")
    return path


def extract_archive(source: Path, destination: Path) -> None:
    total = 0
    with tarfile.open(source, "r:*") as archive:
        members = archive.getmembers()
        if len(members) > MAX_FILES:
            raise ResultsError(f"archive contains too many entries ({len(members)})")
        for member in members:
            path = _safe_member_path(member.name)
            if member.issym() or member.islnk():
                raise ResultsError(f"archive contains a link: {member.name!r}")
            if not (member.isfile() or member.isdir()):
                raise ResultsError(f"archive contains an unsupported entry: {member.name!r}")
            total += member.size
            if total > MAX_UNCOMPRESSED:
                raise ResultsError("archive expands beyond the configured size limit")
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise ResultsError(f"could not read archive member: {member.name!r}")
                with extracted, open(target, "wb") as dst:
                    shutil.copyfileobj(extracted, dst)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extension(path: Path) -> str:
    suffix = path.suffix.lower().lstrip(".")
    if not suffix:
        return "txt"
    if suffix == "gz" and path.name.lower().endswith(".tar.gz"):
        return "tgz"
    return re.sub(r"[^a-z0-9_+-]", "_", suffix) or "txt"


def _category(name: str, extension: str) -> str:
    lower = name.lower()
    if lower.endswith(".dcm") or extension == "dcm":
        return "dicom"
    if extension in {"csv", "tsv"}:
        return "table"
    if extension == "root":
        return "root"
    if "phsp" in lower or lower.endswith(".header"):
        return "phase-space"
    if extension in {"log", "txt"}:
        return "text"
    if extension in {"bin", "dat"}:
        return "binary"
    return "other"


def _unique_dataset_name(relative: PurePosixPath, used: set[str]) -> str:
    base = relative.name
    if base in used:
        base = "__".join(relative.parts)
    candidate = base
    counter = 2
    stem = Path(base).stem
    suffix = "".join(Path(base).suffixes)
    while candidate in used:
        candidate = f"{stem}_{counter}{suffix}"
        counter += 1
    used.add(candidate)
    return candidate


def debundle(source: Path, output_dir: Path, results_dir: Path, create_archive: bool) -> dict:
    manifest: dict = {
        "status": "ok",
        "source": source.name,
        "source_sha256": _sha256(source),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "files": [],
        "file_count": 0,
        "total_bytes": 0,
        "log_found": False,
        "warnings": [],
    }
    with tempfile.TemporaryDirectory(prefix="topas-results-", dir=Path.cwd()) as tmp:
        extracted = Path(tmp) / "extracted"
        extracted.mkdir()
        extract_archive(source, extracted)

        results_dir.mkdir(parents=True, exist_ok=True)
        used_names: set[str] = set()
        log_source = None
        for candidate in sorted(extracted.rglob("*")):
            if candidate.is_file() and candidate.name.lower() == "topas.log":
                log_source = candidate
                break

        for path in sorted(extracted.rglob("*")):
            if not path.is_file():
                continue
            relative = PurePosixPath(path.relative_to(extracted).as_posix())
            if relative.name in METADATA_NAMES or relative.name.lower() == "topas.log":
                continue
            dataset_name = _unique_dataset_name(relative, used_names)
            destination = results_dir / dataset_name
            shutil.copyfile(path, destination)
            size = destination.stat().st_size
            manifest["files"].append(
                {
                    "source_path": relative.as_posix(),
                    "dataset_name": dataset_name,
                    "extension": _extension(destination),
                    "category": _category(dataset_name, _extension(destination)),
                    "bytes": size,
                    "sha256": _sha256(destination),
                }
            )
            manifest["total_bytes"] += size

        if log_source is not None:
            log_destination = output_dir / "topas.log"
            shutil.copyfile(log_source, log_destination)
            manifest["log_found"] = True
            manifest["log_bytes"] = log_destination.stat().st_size
            manifest["log_sha256"] = _sha256(log_destination)
        else:
            placeholder = output_dir / "topas.log"
            placeholder.write_text(
                "No topas.log was present in the transport archive.\n", encoding="utf-8"
            )
            manifest["warnings"].append("transport archive did not contain topas.log")

        if not manifest["files"]:
            # A log-only run is still a valid pipeline result. Give Galaxy a
            # non-empty collection by exposing the log as a dataset too.
            fallback = results_dir / "topas.log"
            shutil.copyfile(output_dir / "topas.log", fallback)
            used_names.add("topas.log")
            manifest["files"].append(
                {
                    "source_path": "topas.log",
                    "dataset_name": "topas.log",
                    "extension": "log",
                    "category": "text",
                    "bytes": fallback.stat().st_size,
                    "sha256": _sha256(fallback),
                }
            )
            manifest["total_bytes"] += fallback.stat().st_size
            manifest["warnings"].append(
                "no simulation output files were found; the log is the only result"
            )

        manifest["file_count"] = len(manifest["files"])

        summary_path = output_dir / "summary.csv"
        with open(summary_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=[
                    "dataset_name",
                    "source_path",
                    "category",
                    "extension",
                    "bytes",
                    "sha256",
                ],
            )
            writer.writeheader()
            for item in manifest["files"]:
                writer.writerow({key: item[key] for key in writer.fieldnames})

        if create_archive:
            archive_path = output_dir / "results.tgz"
            with tarfile.open(archive_path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
                for path in sorted(results_dir.iterdir()):
                    if path.is_file():
                        archive.add(path, arcname=path.name)
            manifest["archive"] = {
                "name": "results.tgz",
                "bytes": archive_path.stat().st_size,
                "sha256": _sha256(archive_path),
            }

    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="transport TAR.GZ")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--results-dir", required=True, type=Path)
    parser.add_argument(
        "--create-archive",
        action="store_true",
        help="also write results.tgz for download",
    )
    parser.add_argument("--summary", type=Path, help="final summary.csv path")
    parser.add_argument("--manifest", type=Path, help="final manifest.json path")
    parser.add_argument("--log-output", type=Path, help="final topas.log path")
    parser.add_argument("--archive", type=Path, help="final results.tgz path")
    args = parser.parse_args()

    try:
        manifest = debundle(
            args.input, args.output_dir, args.results_dir, args.create_archive
        )
        for generated, requested in (
            (args.output_dir / "summary.csv", args.summary),
            (args.output_dir / "manifest.json", args.manifest),
            (args.output_dir / "topas.log", args.log_output),
            (args.output_dir / "results.tgz", args.archive),
        ):
            if requested is not None and generated.exists():
                requested.parent.mkdir(parents=True, exist_ok=True)
                if generated.resolve() != requested.resolve():
                    shutil.move(str(generated), str(requested))
    except (ResultsError, OSError, tarfile.TarError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    for warning in manifest["warnings"]:
        print(f"WARNING: {warning}", file=sys.stderr)
    print(
        f"Debundled {manifest['file_count']} result file(s), "
        f"{manifest['total_bytes']} bytes.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
