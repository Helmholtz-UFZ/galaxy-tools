#!/usr/bin/env python3
"""Validate and normalise an OpenTOPAS run bundle.

The bundle is the unit of work exchanged with Galaxy:

    run.txt                 top-level parameter file
    <include files>         referenced by includeFile = ...
    <dicom directory>/      optional
    <phase-space file>      optional

Input may be a ZIP or TAR.GZ archive. The output is always a deterministic
TAR.GZ with run.txt (or the single top-level parameter file renamed to
run.txt) at the archive root.

Exit codes:
    0  valid bundle, normalised archive written
    2  invalid bundle, report written and message printed to stderr
"""

from __future__ import annotations

import argparse
import fnmatch
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

MAX_FILES = 200_000
MAX_UNCOMPRESSED = 20 * 1024**3  # 20 GiB, a guard against archives bombs
PARAMETER_TYPES = {"d", "u", "i", "b", "s", "dv", "uv", "iv", "bv", "sv"}
SCORER_QUANTITIES = {
    "ambientdoseequivalent",
    "dosetomedium",
    "dosetowater",
    "dosetomaterial",
    "energydeposit",
    "protonlet",
    "protonlet_denominator",
    "charge",
    "effectivecharge",
    "kineticenergyatsurface",
    "fluence",
    "energyfluence",
    "origincount",
    "stepcount",
    "pet",
    "surfacecurrent",
    "surfacetrackcount",
    "opticalphotoncount",
    "phasespace",
}
SOURCE_TYPES = {
    "beam",
    "isotropic",
    "volumetric",
    "distributed",
    "phasespace",
    "phasespaceold",
    "emittance",
    "environment",
}
PHASE_SPACE_SUFFIXES = (".phsp", ".header")
INCLUDE_RE = re.compile(
    r"^\s*includeFile\s*=\s*(?P<value>.+?)\s*(?:#.*)?$", re.IGNORECASE
)
PARAM_RE = re.compile(r"^\s*(?P<type>[a-zA-Z]+)\s*:\s*(?P<name>[^=\s]+)\s*=\s*(?P<value>.*)$")


class BundleError(Exception):
    """Raised when the bundle cannot be accepted."""


def _is_within(base: Path, candidate: Path) -> bool:
    try:
        candidate.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _safe_member_path(name: str) -> PurePosixPath:
    """Reject absolute, parent-traversing and empty archive member names."""
    normalised = name.replace("\\", "/")
    path = PurePosixPath(normalised)
    if path.is_absolute() or not path.parts:
        raise BundleError(f"archive contains an absolute or empty path: {name!r}")
    if any(part in ("", ".", "..") for part in path.parts):
        raise BundleError(f"archive contains an unsafe path: {name!r}")
    return path


def _extract_zip(source: Path, destination: Path) -> None:
    total = 0
    with zipfile.ZipFile(source) as archive:
        members = archive.infolist()
        if len(members) > MAX_FILES:
            raise BundleError(f"archive contains too many entries ({len(members)})")
        for member in members:
            path = _safe_member_path(member.filename)
            if member.is_dir():
                (destination / path).mkdir(parents=True, exist_ok=True)
                continue
            mode = member.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise BundleError(f"archive contains a symbolic link: {member.filename!r}")
            total += member.file_size
            if total > MAX_UNCOMPRESSED:
                raise BundleError("archive expands beyond the configured size limit")
            target = destination.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)


def _extract_tar(source: Path, destination: Path) -> None:
    total = 0
    with tarfile.open(source, "r:*") as archive:
        members = archive.getmembers()
        if len(members) > MAX_FILES:
            raise BundleError(f"archive contains too many entries ({len(members)})")
        for member in members:
            path = _safe_member_path(member.name)
            if member.issym() or member.islnk():
                raise BundleError(f"archive contains a link: {member.name!r}")
            if not (member.isfile() or member.isdir()):
                raise BundleError(f"archive contains an unsupported entry: {member.name!r}")
            total += member.size
            if total > MAX_UNCOMPRESSED:
                raise BundleError("archive expands beyond the configured size limit")
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise BundleError(f"could not read archive member: {member.name!r}")
                with extracted, open(target, "wb") as dst:
                    shutil.copyfileobj(extracted, dst)


def extract_archive(source: Path, destination: Path) -> str:
    if zipfile.is_zipfile(source):
        _extract_zip(source, destination)
        return "zip"
    if tarfile.is_tarfile(source):
        _extract_tar(source, destination)
        return "tar"
    raise BundleError("input is neither a ZIP nor a TAR archive")


def _flatten_single_root(root: Path) -> Path:
    """Strip a redundant single top-level directory."""
    entries = [entry for entry in root.iterdir() if entry.name not in (".DS_Store",)]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return root


def _find_top_parameter(bundle_root: Path) -> tuple[Path, bool]:
    candidates = sorted(
        path for path in bundle_root.iterdir() if path.is_file() and path.suffix.lower() == ".txt"
    )
    run_txt = next((p for p in candidates if p.name.lower() == "run.txt"), None)
    if run_txt is not None:
        if re.search(r"\s", run_txt.name):
            raise BundleError("run.txt must not contain whitespace in its name")
        return run_txt, False
    # A single top-level .txt file is accepted and will be renamed run.txt.
    if len(candidates) == 1:
        if re.search(r"\s", candidates[0].name):
            raise BundleError("the top-level parameter file must not contain whitespace in its name")
        return candidates[0], True
    names = ", ".join(p.name for p in candidates) or "none"
    raise BundleError(
        "run.txt is missing and there is not exactly one top-level .txt parameter file "
        f"(found: {names})"
    )


def _strip_comment(value: str) -> str:
    in_quotes = False
    quote = ""
    for index, char in enumerate(value):
        if char in ('"', "'"):
            if in_quotes and char == quote:
                in_quotes = False
                quote = ""
            elif not in_quotes:
                in_quotes = True
                quote = char
        elif char == "#" and not in_quotes:
            return value[:index]
    return value


def _parse_include_value(raw: str) -> list[str]:
    value = _strip_comment(raw).strip()
    if not value:
        return []
    tokens = re.findall(r'"([^"]*)"|\'([^\']*)\'|([^\s]+)', value)
    return [next(part for part in token if part) for token in tokens]


def _resolve_include(
    bundle_root: Path, including_file: Path, value: str, report: dict
) -> Path:
    candidate_text = value.strip()
    if not candidate_text or candidate_text == "TOPAS_Built_In_Defaults":
        return including_file
    if os.path.isabs(candidate_text):
        raise BundleError(
            f"{including_file.relative_to(bundle_root)} uses an absolute includeFile: {value!r}"
        )
    # TOPAS opens includeFile values with std::ifstream(fileSpec), so they are
    # resolved against the process working directory (the bundle root), not
    # against the including file. See TsParameterFile.cc:190,223-230.
    candidate = (bundle_root / candidate_text).resolve()
    if not _is_within(bundle_root, candidate):
        raise BundleError(
            f"{including_file.relative_to(bundle_root)} includes a path outside the bundle: {value!r}"
        )
    if not candidate.is_file():
        # Keep the unique-basename diagnostic: a file that exists elsewhere is a
        # likely layout mistake, but TOPAS would still fail to open it.
        basename = Path(candidate_text).name
        matches = sorted(
            path.relative_to(bundle_root).as_posix()
            for path in bundle_root.rglob(basename)
            if path.is_file()
        )
        hint = ""
        if matches:
            hint = (
                f"; TOPAS resolves includeFile relative to the bundle root, not the "
                f"including file. Found {basename!r} at: {', '.join(matches)}"
            )
        raise BundleError(
            f"includeFile {value!r} referenced by {including_file.relative_to(bundle_root)} "
            f"does not exist at the bundle root{hint}"
        )
    return candidate


def _walk_includes(bundle_root: Path, top_file: Path, report: dict) -> list[Path]:
    seen: set[Path] = set()
    ordered: list[Path] = []
    stack: list[Path] = []

    def visit(path: Path) -> None:
        path = path.resolve()
        if path in stack:
            cycle = " -> ".join(str(p.relative_to(bundle_root)) for p in stack + [path])
            raise BundleError(f"includeFile cycle detected: {cycle}")
        if path in seen:
            return
        seen.add(path)
        ordered.append(path)
        stack.append(path)
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = INCLUDE_RE.match(line)
            if not match:
                continue
            for value in _parse_include_value(match.group("value")):
                visit(_resolve_include(bundle_root, path, value, report))
        stack.pop()

    visit(top_file)
    return ordered


def _parse_parameters(files: list[Path]) -> list[dict]:
    parameters: list[dict] = []
    for path in files:
        for line_number, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
        ):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            match = PARAM_RE.match(line)
            if not match:
                continue
            parameter_type = match.group("type")
            if parameter_type.lower() not in PARAMETER_TYPES:
                continue
            parameters.append(
                {
                    "file": path,
                    "line": line_number,
                    "type": parameter_type,
                    "name": match.group("name"),
                    "value": _strip_comment(match.group("value")).strip(),
                }
            )
    return parameters


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def _check_parameter_semantics(bundle_root: Path, parameters: list[dict], report: dict) -> None:
    by_name: dict[str, list[dict]] = {}
    for parameter in parameters:
        by_name.setdefault(parameter["name"].lower(), []).append(parameter)

    for name, values in by_name.items():
        if name.endswith("/quantity"):
            quantity = _unquote(values[-1]["value"]).lower()
            if quantity and quantity not in SCORER_QUANTITIES:
                report["warnings"].append(
                    f"scorer quantity {quantity!r} is not built in; it must be provided by an extension"
                )
        if name.endswith("/type") and name.startswith("so/"):
            source_type = _unquote(values[-1]["value"]).lower()
            if source_type and source_type not in SOURCE_TYPES:
                report["warnings"].append(
                    f"source type {source_type!r} is not built in; it must be provided by an extension"
                )

    path_suffixes = (
        "/inputfile",
        "/filename",
        "/phasespacefilename",
        "/headerfile",
        "/dicomfile",
        "/rtstructfile",
        "/rtdosefile",
        "/ctfile",
    )
    for parameter in parameters:
        name = parameter["name"].lower()
        if not name.endswith(path_suffixes):
            continue
        value = _unquote(parameter["value"])
        if not value or value.lower() in {"none", "null"}:
            continue
        if os.path.isabs(value):
            report["warnings"].append(
                f"{parameter['name']} uses an absolute path ({value!r}); the bundle is not self-contained"
            )
            continue
        candidate = (bundle_root / value).resolve()
        if not _is_within(bundle_root, candidate):
            report["warnings"].append(
                f"{parameter['name']} points outside the bundle ({value!r})"
            )
        elif not candidate.exists():
            # TsCAD InputFile is a stem: TOPAS appends the format suffix
            # (TsCADComponent.cc:211). Do not warn when the suffixed file exists.
            stem_suffixes = (
                (".stl", ".ply", ".node", ".ele")
                if name.endswith("/inputfile")
                else ()
            )
            if not any(
                (bundle_root / f"{value}{suffix}").is_file()
                for suffix in stem_suffixes
            ):
                report["warnings"].append(
                    f"{parameter['name']} points to a missing path ({value!r}); confirm it is produced at runtime"
                )

    for parameter in parameters:
        name = parameter["name"].lower()
        if not name.endswith("/outputfile"):
            continue
        value = _unquote(parameter["value"])
        if not value:
            continue
        output = (bundle_root / value).resolve()
        if not _is_within(bundle_root, output):
            report["warnings"].append(
                f"{parameter['name']} writes outside the bundle ({value!r})"
            )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalise(bundle_root: Path, destination: Path) -> None:
    """Write a deterministic TAR.GZ with sorted members and fixed metadata."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    # GzipFile with mtime=0 keeps the archive byte-for-byte reproducible.
    with open(destination, "wb") as raw:
        with gzip.GzipFile(
            filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=6
        ) as compressed:
            with tarfile.open(
                fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT
            ) as archive:
                for path in sorted(bundle_root.rglob("*")):
                    if path == destination or not path.exists():
                        continue
                    relative = path.relative_to(bundle_root).as_posix()
                    info = archive.gettarinfo(str(path), arcname=relative)
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    info.mtime = 0
                    info.mode = 0o755 if path.is_dir() else 0o644
                    if path.is_file():
                        with open(path, "rb") as handle:
                            archive.addfile(info, handle)
                    else:
                        archive.addfile(info)


def validate(source: Path, output: Path, report_path: Path) -> dict:
    report: dict = {
        "status": "invalid",
        "source": source.name,
        "source_sha256": _sha256(source),
        "archive_format": None,
        "bundle_root": ".",
        "top_parameter": None,
        "top_parameter_renamed": False,
        "include_files": [],
        "parameter_count": 0,
        "scorer_quantities": [],
        "source_types": [],
        "warnings": [],
        "errors": [],
    }
    try:
        with tempfile.TemporaryDirectory(prefix="topas-validate-", dir=Path.cwd()) as tmp:
            staging = Path(tmp) / "extracted"
            staging.mkdir()
            report["archive_format"] = extract_archive(source, staging)
            bundle_root = _flatten_single_root(staging)
            report["bundle_root"] = "." if bundle_root == staging else bundle_root.name

            top_file, renamed = _find_top_parameter(bundle_root)
            report["top_parameter"] = "run.txt" if renamed else top_file.name
            report["top_parameter_renamed"] = renamed

            included = _walk_includes(bundle_root, top_file, report)
            report["include_files"] = sorted(
                path.relative_to(bundle_root).as_posix() for path in included
            )
            parameters = _parse_parameters(included)
            report["parameter_count"] = len(parameters)
            report["scorer_quantities"] = sorted(
                {
                    _unquote(p["value"]).lower()
                    for p in parameters
                    if p["name"].lower().endswith("/quantity")
                }
            )
            report["source_types"] = sorted(
                {
                    _unquote(p["value"]).lower()
                    for p in parameters
                    if p["name"].lower().startswith("so/")
                    and p["name"].lower().endswith("/type")
                }
            )
            _check_parameter_semantics(bundle_root, parameters, report)

            if report["warnings"]:
                # Warnings are advisory, but they must be visible in the report.
                pass

            if renamed:
                top_file.rename(bundle_root / "run.txt")
            _normalise(bundle_root, output)

        report["status"] = "valid"
        report["output_sha256"] = _sha256(output)
        report["output_bytes"] = output.stat().st_size
    except BundleError as exc:
        report["errors"].append(str(exc))
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile) as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}")

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="ZIP or TAR.GZ run bundle")
    parser.add_argument("--output", required=True, type=Path, help="normalised TAR.GZ")
    parser.add_argument("--report", required=True, type=Path, help="JSON validation report")
    args = parser.parse_args()

    report = validate(args.input, args.output, args.report)
    if report["status"] != "valid":
        for error in report["errors"]:
            print(f"ERROR: {error}", file=sys.stderr)
        print(
            f"Bundle rejected; see {args.report} for details.",
            file=sys.stderr,
        )
        return 2

    for warning in report["warnings"]:
        print(f"WARNING: {warning}", file=sys.stderr)
    print(
        f"Validated {report['parameter_count']} parameters in "
        f"{len(report['include_files'])} parameter files.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
