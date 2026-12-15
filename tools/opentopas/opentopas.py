#!/usr/bin/env python3
"""Run OpenTOPAS on an uploaded config file and one geometry file.

Symlinks both uploads under their names, aliases the geometry to the name the
config asks for when it differs, runs ``topas galaxy_run.txt``, copies what
TOPAS wrote to the outputs and gives the main CSV a header row.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

INCLUDE_RE = re.compile(r'\s*includeFile\s*=\s*"?([^"\s#]+)', re.IGNORECASE)
INPUT_FILE_RE = re.compile(r'InputFile\s*=\s*"([^"]+)"')
HISTORY_RE = re.compile(
    r"^\s*[a-z]{1,2}\s*:\s*(So/[A-Za-z0-9_]+/NumberOfHistoriesIn(?:Run|RandomJob))\s*=",
    re.MULTILINE,
)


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


def read_staging(path: Path) -> dict[str, tuple[str, Path]]:
    files: dict[str, tuple[str, Path]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        role, name, source = line.split("\t")
        relative = PurePosixPath(name)
        if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
            raise SystemExit(f"unsafe file name: {name!r}")
        files[role] = (relative.as_posix(), Path(source))
    if "config" not in files or "geometry" not in files:
        raise SystemExit("staging manifest must contain a config and a geometry line")
    return files


def ensure_g4data() -> None:
    """Use a local test-data/G4Data copy when the configured directory is empty."""
    configured = Path(os.environ.get("TOPAS_G4_DATA_DIR") or "/Applications/G4Data")
    if configured.is_dir() and any(configured.iterdir()):
        return
    local = Path(__file__).resolve().parent / "test-data" / "G4Data"
    if local.is_dir() and any(local.iterdir()):
        os.environ["TOPAS_G4_DATA_DIR"] = str(local)
        print(f"Geant4 data: {local}", file=sys.stderr)


def geometry_aliases(config_text: str, staged: set[str], geometry_name: str) -> list[str]:
    """Names the config references that only the geometry upload can fill."""
    missing = [
        match.group(1)
        for line in config_text.splitlines()
        if (match := INCLUDE_RE.match(line))
        and match.group(1) != "TOPAS_Built_In_Defaults"
        and match.group(1) not in staged
    ]
    if not missing and geometry_name.lower().endswith(".stl"):
        for match in INPUT_FILE_RE.finditer(config_text):
            stem = match.group(1)
            if not stem.lower().endswith(".stl") and stem + ".stl" not in staged:
                missing.append(stem + ".stl")
    aliases = sorted(set(missing))
    if len(aliases) > 1:
        raise SystemExit(
            "the config references files that were not uploaded: " + ", ".join(aliases)
        )
    return aliases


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
                part for part in (_slug(match.group(1)), _slug(match.group(2)), _slug(match.group(3))) if part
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", required=True, type=Path)
    parser.add_argument("--wrapper", required=True, type=Path)
    parser.add_argument("--outputs", required=True, type=Path)
    parser.add_argument("--dose", required=True, type=Path)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--particles", type=int)
    args = parser.parse_args()

    files = read_staging(args.staging)
    config_name, config_path = files["config"]
    geometry_name, geometry_path = files["geometry"]

    work = Path("deck")
    work.mkdir()
    staged = {config_name, geometry_name}
    for name, path in ((config_name, config_path), (geometry_name, geometry_path)):
        target = work.joinpath(*PurePosixPath(name).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(path.resolve(), target)

    aliases = geometry_aliases(
        config_path.read_text(encoding="utf-8", errors="replace"), staged, geometry_name
    )
    for alias in aliases:
        target = work.joinpath(*PurePosixPath(alias).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(geometry_path.resolve(), target)
        staged.add(alias)

    threads = os.environ.get("GALAXY_SLOTS", "").strip()
    if not threads.isdigit() or int(threads) < 1:
        threads = "1"
    overrides = [f"i:Ts/NumberOfThreads = {threads}"]
    if args.particles:
        names: list[str] = []
        texts = [config_name, geometry_name, *aliases]
        for name in texts:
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
    (work / args.wrapper.name).write_text(
        wrapper_text + "\n".join(overrides) + "\n", encoding="utf-8"
    )
    ensure_g4data()
    with open(args.log, "w", encoding="utf-8") as log:
        result = subprocess.run(
            ["topas", args.wrapper.name],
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
        if relative in staged or relative == args.wrapper.name:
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
