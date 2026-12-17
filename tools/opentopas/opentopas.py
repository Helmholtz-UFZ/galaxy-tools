#!/usr/bin/env python3
"""Run OpenTOPAS on uploaded parameter files and data.

Stages the uploaded configs and typed data files under their names in the run
directory, aliases files that the config references by another name, runs
``topas galaxy_run.txt``, copies what TOPAS wrote to the outputs and gives the
main CSV a header row.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

INCLUDE_LINE_RE = re.compile(r"^\s*includeFile\s*=\s*(.+)$", re.IGNORECASE)
HISTORY_RE = re.compile(
    r"^\s*[a-z]{1,2}\s*:\s*(So/[A-Za-z0-9_]+/NumberOfHistoriesIn(?:Run|RandomJob))\s*=",
    re.MULTILINE,
)
CAD_TYPE_RE = re.compile(
    r'^\s*[a-z]{1,2}\s*:\s*Ge/([A-Za-z0-9_]+)/Type\s*=\s*"TsCAD"', re.IGNORECASE | re.MULTILINE
)
DICOM_DIR_RE = re.compile(r'DicomDirectory\s*=\s*"([^"]+)"', re.IGNORECASE)

SINGLE_DATA_TYPES = {
    "topas_include",
    "cad_geometry",
    "image_cube",
    "xcat_metadata",
    "aperture",
    "compensator",
    "tle_table",
    "seed_file",
}
MULTI_DATA_TYPES = {
    "dicom_patient",
    "dicom_dosegrid",
    "phase_space",
    "restored_results",
}
DATA_TYPES = SINGLE_DATA_TYPES | MULTI_DATA_TYPES


def read_text(path: Path) -> str:
    try:
        if path.stat().st_size > 10 * 1024 * 1024:
            return ""
        data = path.read_bytes()
    except OSError:
        return ""
    if b"\0" in data[:1024]:
        return ""
    return data.decode("utf-8", errors="replace")


def safe_relative(value: str, what: str) -> str:
    value = value.strip()
    relative = PurePosixPath(value)
    if (
        not value
        or relative.is_absolute()
        or "\\" in value
        or any(part in ("", ".", "..") for part in relative.parts)
    ):
        raise SystemExit(f"unsafe {what} name: {value!r}")
    return relative.as_posix()


def unique_name(name: str, used: set[str]) -> str:
    if name not in used:
        return name
    path = PurePosixPath(name)
    suffix = path.suffix
    stem = path.name[: -len(suffix)] if suffix else path.name
    index = 2
    while True:
        candidate = path.with_name(f"{stem}_{index}{suffix}").as_posix()
        if candidate not in used:
            return candidate
        index += 1


def link_stage(work: Path, name: str, source: Path, staged: set[str]) -> None:
    target = work / name
    if target.exists() or target.is_symlink():
        raise SystemExit(f"duplicate staged path: {name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(source.resolve(), target)
    staged.add(name)


def read_staging(path: Path) -> tuple[list[tuple[str, Path]], list[dict]]:
    configs: list[tuple[str, Path]] = []
    groups: list[dict] = []
    current: dict | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        kind = parts[0].strip()
        if kind == "config":
            if len(parts) < 3:
                raise SystemExit(f"malformed config line: {line!r}")
            configs.append((parts[1].strip(), Path(parts[2].strip())))
        elif kind == "data_group":
            if len(parts) < 2:
                raise SystemExit(f"malformed data_group line: {line!r}")
            raw_name = parts[2].strip() if len(parts) > 2 else ""
            if raw_name == "None":
                raw_name = ""
            current = {"type": parts[1].strip(), "name": raw_name, "files": []}
            groups.append(current)
        elif kind == "data_file":
            if current is None or len(parts) < 3:
                raise SystemExit(f"malformed data_file line: {line!r}")
            current["files"].append((parts[1].strip(), Path(parts[2].strip())))
        else:
            raise SystemExit(f"unknown staging line: {line!r}")
    if not configs:
        raise SystemExit("at least one config file is required")
    for group in groups:
        if group["type"] not in DATA_TYPES:
            raise SystemExit(f"unsupported data type: {group['type']}")
        if not group["files"]:
            raise SystemExit(f"no file given for data type {group['type']}")
    return configs, groups


def include_refs(text: str) -> list[str]:
    refs: list[str] = []
    for line in text.splitlines():
        match = INCLUDE_LINE_RE.match(line)
        if not match:
            continue
        value = match.group(1).split("#", 1)[0]
        for token in value.split():
            token = token.strip("\"'")
            if token and token != "TOPAS_Built_In_Defaults" and token not in refs:
                refs.append(token)
    return refs


def dicom_directories(text: str) -> list[str]:
    dirs: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for match in DICOM_DIR_RE.finditer(line):
            if match.group(1) not in dirs:
                dirs.append(match.group(1))
    return dirs


def cad_references(text: str) -> list[tuple[str, str | None]]:
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    components = sorted(set(CAD_TYPE_RE.findall("\n".join(lines))))
    refs: list[tuple[str, str | None]] = []
    for component in components:
        input_match = None
        format_match = None
        for line in lines:
            if input_match is None:
                input_match = re.search(
                    rf'Ge/{re.escape(component)}/InputFile\s*=\s*"([^"]+)"', line, re.IGNORECASE
                )
            if format_match is None:
                format_match = re.search(
                    rf'Ge/{re.escape(component)}/FileFormat\s*=\s*"([^"]+)"', line, re.IGNORECASE
                )
        if not input_match:
            continue
        refs.append(
            (
                input_match.group(1),
                format_match.group(1).lower() if format_match else None,
            )
        )
    return refs


def strip_known_suffix(name: str, suffixes: tuple[str, ...]) -> str:
    lowered = name.lower()
    for suffix in suffixes:
        if lowered.endswith(suffix):
            return name[: -len(suffix)]
    return name


def ensure_g4data() -> None:
    """Use a local test-data/G4Data copy when the configured directory is empty."""
    configured = Path(os.environ.get("TOPAS_G4_DATA_DIR") or "/Applications/G4Data")
    if configured.is_dir() and any(configured.iterdir()):
        return
    local = Path(__file__).resolve().parent / "test-data" / "G4Data"
    if local.is_dir() and any(local.iterdir()):
        os.environ["TOPAS_G4_DATA_DIR"] = str(local)
        print(f"Geant4 data: {local}", file=sys.stderr)


def _slug(value: str) -> str:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", value.strip())
    return re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_") or "value"


def header_from_comments(comments: list[str], columns: int) -> list[str]:
    """Turn a TOPAS comment block into column names for Galaxy."""
    axes: list[str] = []
    value = None
    for line in comments:
        body = line.lstrip("#").strip()
        axis = re.match(r"([XYZ])\s+in\s+\d+\s+bins?\s+of\s+\S+\s+\S+", body)
        if axis:
            axes.append(axis.group(1).lower())
            continue
        match = re.match(r"(.+?)\s*\(\s*([^)]+?)\s*\)\s*:\s*(\S+)", body)
        if match and value is None:
            value = "_".join(
                part
                for part in (_slug(match.group(1)), _slug(match.group(2)), _slug(match.group(3)))
                if part
            )
    names = [
        f"{axes[i]}_bin" if i < len(axes) else f"axis_{i + 1}_bin"
        for i in range(max(columns - 1, 0))
    ]
    names.append(value or "value")
    return names


def normalise_csv(source: Path, destination: Path) -> None:
    """Replace the comment block with a header row; TOPAS writes none."""
    text = source.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    if not lines or not lines[0].startswith("# TOPAS"):
        destination.write_text(text, encoding="utf-8")
        return
    comments = [line for line in lines if line.startswith("#")]
    data = [line for line in lines if line and not line.startswith("#")]
    if not data:
        destination.write_text(text, encoding="utf-8")
        return
    header = header_from_comments(comments, len(data[0].split(",")))
    destination.write_text("\n".join([",".join(header), *data]) + "\n", encoding="utf-8")


def stage_configs(
    work: Path, configs: list[tuple[str, Path]], staged: set[str]
) -> list[tuple[str, Path]]:
    used: set[str] = set()
    staged_configs: list[tuple[str, Path]] = []
    for identifier, source in configs:
        name = safe_relative(identifier or source.name, "config file")
        if name in used:
            raise SystemExit(f"two config files have the same name: {name}")
        used.add(name)
        link_stage(work, name, source, staged)
        staged_configs.append((name, source))
    return staged_configs


def stage_data(
    work: Path,
    groups: list[dict],
    config_texts: list[str],
    staged: set[str],
) -> None:
    referenced_dirs = {
        directory for text in config_texts for directory in dicom_directories(text)
    }
    for group in groups:
        data_type = group["type"]
        files: list[tuple[str, Path]] = group["files"]
        explicit = group["name"].strip()
        group["explicit"] = bool(explicit)
        group["staged"] = []

        if data_type in SINGLE_DATA_TYPES:
            if len(files) != 1:
                raise SystemExit(f"data type {data_type} expects one file")
            identifier, source = files[0]
            if explicit:
                target = explicit
                if data_type == "cad_geometry" and PurePosixPath(target).suffix == "":
                    target += source.suffix
            else:
                target = safe_relative(identifier or source.name, f"{data_type} file")
            target = safe_relative(target, f"{data_type} file")
            link_stage(work, target, source, staged)
            group["staged"].append(target)
            continue

        if data_type in ("dicom_patient", "dicom_dosegrid"):
            if explicit:
                directory = safe_relative(explicit, "DICOM directory")
            elif len(referenced_dirs) == 1:
                directory = safe_relative(next(iter(referenced_dirs)), "DICOM directory")
            else:
                raise SystemExit(
                    f"could not determine the directory name for {data_type}; "
                    "set Name in config to the DicomDirectory value"
                )
            target_dir = work / directory
            used_in_dir = (
                {
                    path.relative_to(target_dir).as_posix()
                    for path in target_dir.rglob("*")
                    if path.is_file() or path.is_symlink()
                }
                if target_dir.exists()
                else set()
            )
            for identifier, source in files:
                filename = PurePosixPath(identifier or source.name).name
                filename = unique_name(safe_relative(filename, "DICOM file"), used_in_dir)
                used_in_dir.add(filename)
                target = f"{directory}/{filename}"
                link_stage(work, target, source, staged)
                group["staged"].append(target)
            continue

        if data_type == "phase_space":
            if len(files) != 2:
                raise SystemExit("phase_space expects exactly two files: .header and .phsp")
            headers = [
                (identifier, source)
                for identifier, source in files
                if identifier.lower().endswith("header")
            ]
            data_files = [
                (identifier, source)
                for identifier, source in files
                if not identifier.lower().endswith("header")
            ]
            if len(headers) != 1 or len(data_files) != 1:
                raise SystemExit("phase_space expects one .header file and one phase-space data file")
            header_identifier, header_source = headers[0]
            _, data_source = data_files[0]
            if explicit:
                base = strip_known_suffix(explicit, (".header", ".phsp"))
            else:
                base = strip_known_suffix(
                    safe_relative(header_identifier or header_source.name, "phase_space file"),
                    (".header",),
                )
            if not base:
                raise SystemExit("phase_space needs a base Name (config PhaseSpaceFileName)")
            for suffix, source in ((".header", header_source), (".phsp", data_source)):
                target = safe_relative(base + suffix, "phase_space file")
                link_stage(work, target, source, staged)
                group["staged"].append(target)
            continue

        if data_type == "restored_results":
            if explicit:
                base = strip_known_suffix(explicit, (".csv", ".binheader", ".bin"))
            else:
                first = files[0][0]
                base = strip_known_suffix(
                    safe_relative(first, "restored_results file"),
                    (".csv", ".binheader", ".bin"),
                )
            if len(files) == 1 and files[0][0].lower().endswith(".csv"):
                target = safe_relative(base + ".csv", "restored_results file")
                link_stage(work, target, files[0][1], staged)
                group["staged"].append(target)
                continue
            if len(files) == 2:
                header = next(
                    (source for identifier, source in files if identifier.lower().endswith(".binheader")),
                    None,
                )
                binary = next(
                    (source for identifier, source in files if identifier.lower().endswith(".bin")),
                    None,
                )
                if header and binary:
                    for suffix, source in ((".binheader", header), (".bin", binary)):
                        target = safe_relative(base + suffix, "restored_results file")
                        link_stage(work, target, source, staged)
                        group["staged"].append(target)
                    continue
            raise SystemExit(
                "restored_results expects one .csv file or a .binheader/.bin pair"
            )


def resolve_aliases(
    work: Path,
    groups: list[dict],
    texts: list[str],
    staged: set[str],
) -> None:
    missing_includes = [
        ref for ref in include_refs("\n".join(texts)) if ref not in staged and not (work / ref).exists()
    ]
    if missing_includes:
        candidates = [
            group
            for group in groups
            if group["type"] == "topas_include" and not group["explicit"] and len(group["files"]) == 1
        ]
        if len(missing_includes) == 1 and len(candidates) == 1:
            target = safe_relative(missing_includes[0], "includeFile")
            link_stage(work, target, candidates[0]["files"][0][1], staged)
            candidates[0]["staged"].append(target)
        else:
            raise SystemExit(
                "the config references files that were not uploaded: "
                + ", ".join(sorted(set(missing_includes)))
                + " (add them as Data files or set their Name)"
            )

    cad_candidates = [
        group
        for group in groups
        if group["type"] == "cad_geometry" and not group["explicit"] and len(group["files"]) == 1
    ]
    missing_cad: list[str] = []
    for stem, file_format in cad_references("\n".join(texts)):
        if stem.lower().endswith((".stl", ".ply")):
            expected = stem
        elif file_format in ("stl", "ply"):
            expected = f"{stem}.{file_format}"
        elif len(cad_candidates) == 1:
            suffix = cad_candidates[0]["files"][0][1].suffix.lower()
            expected = f"{stem}{suffix}" if suffix in (".stl", ".ply") else f"{stem}.stl"
        else:
            expected = f"{stem}.stl"
        if expected not in staged and not (work / expected).exists() and expected not in missing_cad:
            missing_cad.append(expected)
    if missing_cad:
        if len(missing_cad) == 1 and len(cad_candidates) == 1:
            target = safe_relative(missing_cad[0], "CAD file")
            link_stage(work, target, cad_candidates[0]["files"][0][1], staged)
            cad_candidates[0]["staged"].append(target)
        else:
            raise SystemExit(
                "the config references CAD files that were not uploaded: "
                + ", ".join(sorted(missing_cad))
                + " (add them as CAD geometry data or set their Name)"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", required=True, type=Path)
    parser.add_argument("--wrapper", required=True, type=Path)
    parser.add_argument("--outputs", required=True, type=Path)
    parser.add_argument("--dose", required=True, type=Path)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--particles", type=int)
    args = parser.parse_args()

    configs, groups = read_staging(args.staging)
    reference_texts = [read_text(source) for _, source in configs]
    reference_texts += [
        read_text(source)
        for group in groups
        if group["type"] == "topas_include"
        for _, source in group["files"]
    ]

    work = Path("deck")
    work.mkdir()
    staged: set[str] = set()
    stage_configs(work, configs, staged)
    stage_data(work, groups, reference_texts, staged)
    resolve_aliases(work, groups, reference_texts, staged)

    threads = os.environ.get("GALAXY_SLOTS", "").strip()
    if not threads.isdigit() or int(threads) < 1:
        threads = "1"
    overrides = [f"i:Ts/NumberOfThreads = {threads}"]
    if args.particles:
        names: list[str] = []
        for name in sorted(staged):
            for match in HISTORY_RE.finditer(read_text(work / name)):
                if match.group(1) not in names:
                    names.append(match.group(1))
        if not names:
            raise SystemExit(
                "a particle count was given but the deck has no So/*/NumberOfHistoriesInRun"
            )
        overrides += [f"i:{name} = {args.particles}" for name in names]
        print(f"particles: {args.particles} -> {', '.join(names)}", file=sys.stderr)
    print(f"Ts/NumberOfThreads = {threads} (GALAXY_SLOTS)", file=sys.stderr)
    wrapper_text = args.wrapper.read_text(encoding="utf-8")
    if not wrapper_text.endswith("\n"):
        wrapper_text += "\n"
    wrapper_name = args.wrapper.name
    (work / wrapper_name).write_text(
        wrapper_text + "\n".join(overrides) + "\n", encoding="utf-8"
    )
    ensure_g4data()
    with open(args.log, "w", encoding="utf-8") as log:
        result = subprocess.run(
            ["topas", wrapper_name],
            cwd=work,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
        )
        log.write(f"TOPAS exit code: {result.returncode}\n")
    sys.stderr.write(args.log.read_text(encoding="utf-8", errors="replace"))

    args.outputs.mkdir(parents=True, exist_ok=True)
    produced: list[Path] = []
    for path in sorted(work.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(work).as_posix()
        if relative in staged or relative == wrapper_name:
            continue
        target = args.outputs / relative.replace("/", "__")
        shutil.copyfile(path, target)
        produced.append(target)

    tables = [path for path in produced if path.suffix.lower() == ".csv" and path.stat().st_size]
    if tables:
        normalise_csv(max(tables, key=lambda path: path.stat().st_size), args.dose)
    else:
        args.dose.write_text("status,message\nno_csv,no CSV output was produced\n", encoding="utf-8")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
