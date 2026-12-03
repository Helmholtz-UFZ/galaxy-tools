#!/usr/bin/env python3
"""Build an OpenTOPAS run bundle from separate Galaxy inputs.

Inputs:

    --experiment FILE       top-level parameter file (staged as run.txt)
    --geometry FILE         optional STL geometry (staged under the deck stem)
    --includes ARCHIVE      optional TAR.GZ/ZIP of include files and assets
    --assets ARCHIVE        optional TAR.GZ/ZIP of DICOM or phase-space data

The output is the same deterministic TAR.GZ that ``opentopas_setup_validate``
emits, so the existing run/results/report contract is unchanged.

Exit codes:
    0  bundle built, report written
    2  input rejected, report written and message printed to stderr
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tempfile
from pathlib import Path, PurePosixPath

import opentopas_setup_validate as validator

TOOL_VERSION = "0.1.0"


def _copy_file(
    staging_root: Path,
    source: Path,
    archive_path: str,
    kind: str,
    input_name: str,
    mappings: list[dict],
    seen: dict[str, str],
) -> dict:
    """Copy one file into the staging root and record its input mapping."""
    try:
        validator._safe_member_path(archive_path)
    except validator.BundleError as exc:
        raise validator.BundleError(f"{kind} ({input_name}): {exc}") from exc
    if archive_path in seen:
        raise validator.BundleError(
            f"input collision at {archive_path!r}: supplied by {seen[archive_path]} "
            f"and by {kind} ({input_name})"
        )
    target = staging_root.joinpath(*PurePosixPath(archive_path).parts)
    if target.is_dir():
        raise validator.BundleError(
            f"input collision at {archive_path!r}: {kind} ({input_name}) needs a file "
            "where another input created a directory"
        )
    digest = hashlib.sha256()
    total = 0
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(source, "rb") as src, open(target, "wb") as dst:
            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                dst.write(chunk)
                digest.update(chunk)
                total += len(chunk)
    except OSError as exc:
        raise validator.BundleError(
            f"cannot stage {archive_path!r} from {kind} ({input_name}): {exc}"
        ) from exc
    seen[archive_path] = f"{kind} ({input_name})"
    mapping = {
        "source": kind,
        "input_name": input_name,
        "archive_path": archive_path,
        "bytes": total,
        "sha256": digest.hexdigest(),
    }
    mappings.append(mapping)
    return mapping


def _stage_archive(
    source: Path,
    kind: str,
    input_name: str,
    staging_root: Path,
    mappings: list[dict],
    seen: dict[str, str],
) -> dict:
    """Extract an archive safely and copy it into the staging root."""
    summary = {
        "input_name": input_name,
        "input_file_name": source.name,
        "archive_format": None,
        "top_directory": None,
        "file_count": 0,
        "bytes": 0,
    }
    with tempfile.TemporaryDirectory(
        prefix=f"topas-{kind}-", dir=Path.cwd()
    ) as tmp:
        extracted = Path(tmp) / "extracted"
        extracted.mkdir()
        summary["archive_format"] = validator.extract_archive(source, extracted)
        root = validator._flatten_single_root(extracted)
        if root != extracted:
            summary["top_directory"] = root.name
        files = sorted(path for path in root.rglob("*") if path.is_file())
        if not files:
            raise validator.BundleError(
                f"{kind} archive {input_name!r} contains no files"
            )
        for path in files:
            relative = path.relative_to(root).as_posix()
            _copy_file(
                staging_root, path, relative, kind, input_name, mappings, seen
            )
        summary["file_count"] = len(files)
        summary["bytes"] = sum(path.stat().st_size for path in files)
    return summary


def _scan_ascii_stl(path: Path) -> tuple[bool, bool, bool]:
    """Return (starts_with_solid, has_facet, has_endsolid) for an STL file."""
    with open(path, "rb") as handle:
        head = handle.read(16)
        starts_solid = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower().startswith(b"solid")
        handle.seek(0)
        has_facet = False
        has_endsolid = False
        tail = b""
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            data = tail + chunk.lower()
            if b"facet" in data:
                has_facet = True
            if b"endsolid" in data:
                has_endsolid = True
            if has_facet and has_endsolid:
                break
            # Keep a small overlap so a token split across chunks is found.
            tail = data[-8:]
    return starts_solid, has_facet, has_endsolid


def _detect_stl_format(path: Path) -> str:
    """Validate the STL container and return ``ascii`` or ``binary``."""
    size = path.stat().st_size
    if size == 0:
        raise validator.BundleError("geometry file is empty")
    starts_solid, has_facet, has_endsolid = _scan_ascii_stl(path)
    if starts_solid and has_facet and has_endsolid:
        return "ascii"
    binary_hint = ""
    if size >= 84:
        with open(path, "rb") as handle:
            handle.seek(80)
            triangles = struct.unpack("<I", handle.read(4))[0]
        expected = 84 + 50 * triangles
        if size == expected:
            return "binary"
        binary_hint = (
            f"binary STL length {size} != 84 + 50*{triangles} = {expected}"
        )
    else:
        binary_hint = f"file is only {size} bytes, too small for a binary STL"
    if starts_solid:
        raise validator.BundleError(
            "geometry is not a valid ASCII STL: it begins with 'solid' but "
            "is missing 'facet' and/or 'endsolid'"
        )
    raise validator.BundleError(
        f"geometry is not a valid STL: {binary_hint}; an ASCII STL must begin "
        "with 'solid' and contain 'facet' and 'endsolid'"
    )


def _normalise_stem(value: str, label: str) -> str:
    """Validate an ``InputFile`` stem and return it as a POSIX relative path."""
    text = value.strip()
    if not text:
        raise validator.BundleError(f"{label} is empty")
    if text.lower().endswith(".stl"):
        raise validator.BundleError(
            f"{label} = {text!r} already ends in '.stl'; TOPAS appends '.stl' "
            f"(TsCADComponent.cc:211). Use {text[:-4]!r} instead."
        )
    normalised = text.replace("\\", "/")
    pure = PurePosixPath(normalised)
    if (
        pure.is_absolute()
        or normalised.startswith("/")
        or re.match(r"^[A-Za-z]:", normalised)
    ):
        raise validator.BundleError(f"{label} must be a relative path: {text!r}")
    if any(part in ("", ".", "..") for part in pure.parts):
        raise validator.BundleError(f"{label} contains an unsafe path: {text!r}")
    return pure.as_posix()


def _collect_stl_components(parameters: list[dict]) -> list[dict]:
    """Find TsCAD components that use ``FileFormat = "stl"``."""
    components: dict[str, dict[str, str]] = {}
    for parameter in parameters:
        name = parameter["name"]
        lower = name.lower()
        for suffix, key in (
            ("/type", "type"),
            ("/fileformat", "fileformat"),
            ("/inputfile", "inputfile"),
        ):
            if lower.endswith(suffix):
                prefix = name[: -len(suffix)]
                components.setdefault(prefix, {})[key] = validator._unquote(
                    parameter["value"]
                ).strip()
                break
    stl_components: list[dict] = []
    for component, values in sorted(components.items()):
        if values.get("type", "").lower() != "tscad":
            continue
        if values.get("fileformat", "").lower() != "stl":
            continue
        input_file = values.get("inputfile")
        if input_file is None:
            raise validator.BundleError(
                f"{component} is a TsCAD STL component but has no InputFile parameter"
            )
        stem = _normalise_stem(input_file, f"{component}/InputFile")
        stl_components.append({"component": component, "stem": stem})
    return stl_components


def build(args: argparse.Namespace) -> dict:
    """Stage the inputs, validate the deck graph and write the bundle."""
    experiment_name = args.experiment_name or args.experiment.name
    geometry_name = args.geometry_name or (
        args.geometry.name if args.geometry is not None else None
    )
    includes_name = args.includes_name or (
        args.includes.name if args.includes is not None else None
    )
    assets_name = args.assets_name or (
        args.assets.name if args.assets is not None else None
    )
    mappings: list[dict] = []
    seen: dict[str, str] = {}
    report: dict = {
        "status": "rejected",
        "tool": "opentopas_bundle_build",
        "tool_version": TOOL_VERSION,
        "top_parameter": "run.txt",
        "experiment": {
            "original_name": experiment_name,
            "input_file_name": args.experiment.name,
            "archive_path": "run.txt",
            "bytes": None,
            "sha256": None,
        },
        "geometry": {
            "supplied": args.geometry is not None,
            "input_name": geometry_name,
            "input_file_name": (
                args.geometry.name if args.geometry is not None else None
            ),
            "stem": None,
            "archive_path": None,
            "format": None,
            "bytes": None,
            "sha256": None,
            "stl_components": [],
            "policy": None,
        },
        "geometry_stem_override": args.geometry_stem or None,
        "stl_components": [],
        "include_files": [],
        "includes": None,
        "assets": None,
        "mappings": mappings,
        "warnings": [],
        "errors": [],
        "output_sha256": None,
        "output_bytes": None,
    }
    try:
        if not args.experiment.is_file():
            raise validator.BundleError(
                f"experiment file not found: {args.experiment}"
            )
        args.output.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="topas-build-", dir=Path.cwd()
        ) as tmp:
            staging = Path(tmp) / "bundle"
            staging.mkdir()

            mapping = _copy_file(
                staging,
                args.experiment,
                "run.txt",
                "experiment",
                experiment_name,
                mappings,
                seen,
            )
            report["experiment"]["bytes"] = mapping["bytes"]
            report["experiment"]["sha256"] = mapping["sha256"]

            if args.includes is not None:
                report["includes"] = _stage_archive(
                    args.includes,
                    "includes",
                    includes_name,
                    staging,
                    mappings,
                    seen,
                )
            if args.assets is not None:
                report["assets"] = _stage_archive(
                    args.assets,
                    "assets",
                    assets_name,
                    staging,
                    mappings,
                    seen,
                )

            # The experiment is now run.txt. Resolve its include graph with the
            # validator's TOPAS-compatible CWD-relative rules.
            graph_report = {"warnings": []}
            included = validator._walk_includes(
                staging, staging / "run.txt", graph_report
            )
            report["warnings"].extend(graph_report["warnings"])
            report["include_files"] = sorted(
                path.relative_to(staging).as_posix() for path in included
            )
            parameters = validator._parse_parameters(included)
            stl_components = _collect_stl_components(parameters)
            report["stl_components"] = stl_components
            stems = sorted({item["stem"] for item in stl_components})

            _stage_geometry(
                args, report, stl_components, stems, staging, mappings, seen
            )

            validator._normalise(staging, args.output)

        report["status"] = "valid"
        report["output_sha256"] = validator._sha256(args.output)
        report["output_bytes"] = args.output.stat().st_size
    except validator.BundleError as exc:
        report["errors"].append(str(exc))
    except (OSError, ValueError, struct.error) as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # archive backends raise their own exception types
        report["errors"].append(f"{type(exc).__name__}: {exc}")

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def _stage_geometry(
    args: argparse.Namespace,
    report: dict,
    stl_components: list[dict],
    stems: list[str],
    staging: Path,
    mappings: list[dict],
    seen: dict[str, str],
) -> None:
    """Apply the one-STL-per-bundle stem rule."""
    geometry = report["geometry"]
    override = None
    if args.geometry_stem is not None:
        override = _normalise_stem(args.geometry_stem, "geometry_stem")
        report["geometry_stem_override"] = override

    if not stems:
        if args.geometry is not None:
            raise validator.BundleError(
                "a geometry file was supplied but the deck has no TsCAD STL "
                "component (Ge/.../Type = \"TsCAD\" with FileFormat = \"stl\")"
            )
        if override is not None:
            raise validator.BundleError(
                "geometry_stem was supplied but the deck has no TsCAD STL component"
            )
        geometry["policy"] = "no_stl_component"
        report["warnings"].append(
            "the deck has no TsCAD STL component; no geometry was staged"
        )
        return

    if len(stems) > 1:
        raise validator.BundleError(
            "the deck declares multiple distinct TsCAD STL stems ("
            + ", ".join(repr(stem) for stem in stems)
            + "); this builder stages one geometry file. Split the deck or "
            "pre-stage the STL files in the includes archive."
        )

    stem = stems[0]
    geometry["stem"] = stem
    geometry["stl_components"] = sorted(
        {item["component"] for item in stl_components if item["stem"] == stem}
    )
    if override is not None and override != stem:
        raise validator.BundleError(
            f"geometry_stem override {override!r} does not match the deck's "
            f"TsCAD STL InputFile stem {stem!r}"
        )

    target_relative = f"{stem}.stl"
    geometry["archive_path"] = target_relative
    if args.geometry is not None:
        stl_format = _detect_stl_format(args.geometry)
        mapping = _copy_file(
            staging,
            args.geometry,
            target_relative,
            "geometry",
            geometry["input_name"],
            mappings,
            seen,
        )
        geometry.update(
            {
                "format": stl_format,
                "bytes": mapping["bytes"],
                "sha256": mapping["sha256"],
                "policy": "staged",
            }
        )
        return

    target = staging.joinpath(*PurePosixPath(target_relative).parts)
    if target.is_file():
        geometry.update(
            {
                "format": _detect_stl_format(target),
                "bytes": target.stat().st_size,
                "sha256": validator._sha256(target),
                "policy": "provided_by_archive",
            }
        )
        return
    geometry["policy"] = "missing_at_build_time"
    report["warnings"].append(
        f"the deck expects STL geometry at {target_relative!r} but no geometry "
        "input was supplied"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--experiment", required=True, type=Path, help="top-level parameter file"
    )
    parser.add_argument(
        "--experiment-name",
        help="original experiment name for the report (Galaxy element identifier)",
    )
    parser.add_argument(
        "--geometry", type=Path, help="optional STL geometry file"
    )
    parser.add_argument(
        "--geometry-name", help="original geometry name for the report"
    )
    parser.add_argument(
        "--geometry-stem",
        help="override the STL stem inferred from the deck",
    )
    parser.add_argument(
        "--includes", type=Path, help="optional TAR.GZ/ZIP of include files"
    )
    parser.add_argument(
        "--includes-name", help="original includes archive name for the report"
    )
    parser.add_argument(
        "--assets", type=Path, help="optional TAR.GZ/ZIP of DICOM or phase-space data"
    )
    parser.add_argument(
        "--assets-name", help="original assets archive name for the report"
    )
    parser.add_argument(
        "--output", required=True, type=Path, help="normalised TAR.GZ bundle"
    )
    parser.add_argument(
        "--report", required=True, type=Path, help="JSON build report"
    )
    args = parser.parse_args()

    report = build(args)
    if report["status"] != "valid":
        for error in report["errors"]:
            print(f"ERROR: {error}", file=sys.stderr)
        print(
            f"Bundle build rejected; see {args.report} for details.",
            file=sys.stderr,
        )
        return 2

    for warning in report["warnings"]:
        print(f"WARNING: {warning}", file=sys.stderr)
    geometry = report["geometry"]
    geometry_note = (
        f", geometry {geometry['archive_path']!r} ({geometry['format']})"
        if geometry.get("archive_path")
        else ", no STL geometry"
    )
    print(
        f"Built {args.output} from {len(report['mappings'])} files{geometry_note}.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

