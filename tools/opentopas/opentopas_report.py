#!/usr/bin/env python3
"""Build a human-readable OpenTOPAS report from a transport archive.

The transport archive is the TAR.GZ written by the ``opentopas_run`` Galaxy tool.
This script finds binned scorer CSV files, parses the TOPAS comment header and
bin indices, and writes:

* an HTML report with an embedded PNG figure;
* a PNG and an SVG figure for Galaxy's image viewer;
* a normalised profile CSV that Galaxy's chart visualisations can use;
* a JSON summary with provenance and key numbers.

The figures use matplotlib, which is a normal Galaxy tool requirement. On the
local showcase runner it is provided by ``galaxy/.venv-report``.
"""

from __future__ import annotations

import argparse
import base64
import csv
import html
import json
import math
import re
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ImportError as exc:  # pragma: no cover - exercised only without the requirement
    print(
        "ERROR: matplotlib is required by this tool. Install it in the job "
        f"environment (for the local service: galaxy/.venv-report). Details: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(2) from exc


MAX_FILES = 20_000
MAX_UNCOMPRESSED = 2 * 1024**3
METADATA_NAMES = {"topas.log", "manifest.json", "summary.csv", "results.tgz"}
BLUE = "#1f6feb"
ORANGE = "#d97706"
INK = "#0f172a"
MUTED = "#64748b"
GRID = "#e2e8f0"


class ReportError(Exception):
    pass


def _safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or not path.parts:
        raise ReportError(f"archive contains an absolute or empty path: {name!r}")
    if any(part in ("", ".", "..") for part in path.parts):
        raise ReportError(f"archive contains an unsafe path: {name!r}")
    return path


def extract_archive(source: Path, destination: Path) -> None:
    total = 0
    with tarfile.open(source, "r:*") as archive:
        members = archive.getmembers()
        if len(members) > MAX_FILES:
            raise ReportError(f"archive contains too many entries ({len(members)})")
        for member in members:
            path = _safe_member(member.name)
            if member.issym() or member.islnk():
                raise ReportError(f"archive contains a link: {member.name!r}")
            if not (member.isfile() or member.isdir()):
                raise ReportError(f"archive contains an unsupported entry: {member.name!r}")
            total += member.size
            if total > MAX_UNCOMPRESSED:
                raise ReportError("archive expands beyond the configured size limit")
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise ReportError(f"could not read archive member: {member.name!r}")
                with extracted, open(target, "wb") as dst:
                    dst.write(extracted.read())


AXIS_RE = re.compile(
    r"^#\s*([XYZ])\s+in\s+(\d+)\s+bins?\s+of\s+([0-9.eE+\-]+)\s*(\w+)?", re.IGNORECASE
)
QUANTITY_RE = re.compile(r"^#\s*([A-Za-z0-9_]+)\s*\(\s*([^)]*)\s*\)\s*:\s*(.*)$")


def parse_topas_csv(path: Path) -> tuple[dict, list[tuple[list[int], float]]]:
    """Parse a TOPAS binned CSV into metadata plus (indices, value) rows."""
    meta: dict = {
        "scorer": path.stem,
        "component": None,
        "quantity": None,
        "unit": None,
        "bins": {},
        "widths": {},
        "version": None,
        "column_sum": None,
    }
    rows: list[tuple[list[int], float]] = []
    for raw in path.read_text(errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            match = AXIS_RE.match(line)
            if match:
                axis = match.group(1).upper()
                meta["bins"][axis] = int(match.group(2))
                try:
                    meta["widths"][axis] = [float(match.group(3)), (match.group(4) or "").strip()]
                except ValueError:
                    pass
                continue
            match = re.match(r"^#\s*Results for scorer:\s*(.+)$", line, re.IGNORECASE)
            if match:
                meta["scorer"] = match.group(1).strip()
                continue
            match = re.match(r"^#\s*Scored in component:\s*(.+)$", line, re.IGNORECASE)
            if match:
                meta["component"] = match.group(1).strip()
                continue
            match = QUANTITY_RE.match(line)
            if match:
                name = match.group(1)
                if name.lower() not in {"topas", "parameter"}:
                    meta["quantity"] = name
                    meta["unit"] = match.group(2).strip() or None
                    meta["column_sum"] = match.group(3).strip() or None
                continue
            match = re.match(r"^#\s*TOPAS Version:\s*(.+)$", line, re.IGNORECASE)
            if match:
                meta["version"] = match.group(1).strip()
                continue
            continue
        parts = [part.strip() for part in line.split(",")]
        if len(parts) == 1:
            # A scalar scorer writes one value per row and no bin indices.
            try:
                rows.append(([], float(parts[0])))
            except ValueError:
                pass
            continue
        try:
            value = float(parts[-1])
        except ValueError:
            continue
        indices: list[int] = []
        for part in parts[:-1]:
            try:
                indices.append(int(float(part)))
            except ValueError:
                indices = []
                break
        if indices:
            rows.append((indices, value))
    return meta, rows


def _axis_positions(
    meta: dict, data: list[tuple[list[int], float]], axes: list[str]
) -> dict[str, dict[str, object]]:
    """Return unique indices, bin width, unit and display label for each axis."""
    positions: dict[str, dict[str, object]] = {}
    for position, axis in enumerate(axes):
        values = sorted({row[0][position] for row in data if position < len(row[0])})
        width, unit = meta.get("widths", {}).get(axis, [None, ""])
        positions[axis] = {
            "index": position,
            "values": values,
            "width": width,
            "unit": unit or "",
            "label": f"{axis} ({unit})" if unit else axis,
        }
    return positions


def _relative(value: float, maximum: float) -> float:
    if maximum <= 0:
        return 0.0
    return 100.0 * value / maximum


def _style(ax) -> None:
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.tick_params(colors="#475569", labelsize=9)
    for label in (ax.xaxis.label, ax.yaxis.label):
        label.set_color("#334155")


def _footer(fig, meta: dict, log_info: dict) -> None:
    bits = []
    if meta.get("component"):
        bits.append(f"component={meta['component']}")
    if log_info.get("histories"):
        bits.append(f"histories={log_info['histories']}")
    if log_info.get("threads"):
        bits.append(f"threads={log_info['threads']}")
    if log_info.get("seed") is not None:
        bits.append(f"seed={log_info['seed']}")
    if log_info.get("topas_version") or meta.get("version"):
        bits.append(f"TOPAS {log_info.get('topas_version') or meta.get('version')}")
    if log_info.get("geant4_version"):
        bits.append(log_info["geant4_version"])
    if bits:
        fig.text(0.02, 0.012, "  ·  ".join(bits), fontsize=8, color=MUTED)


def plot_profile(
    points: list[tuple[float, float, float]],
    meta: dict,
    log_info: dict,
    png_path: Path,
    svg_path: Path,
) -> None:
    xs = [point[0] for point in points]
    raw = [point[1] for point in points]
    relative = [point[2] for point in points]
    peak_index = max(range(len(points)), key=lambda index: raw[index])
    peak_x = xs[peak_index]
    positive = [value for value in raw if value > 0]
    floor = max(positive) * 1e-4 if positive else 1e-30

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(12.8, 5.4), gridspec_kw={"width_ratios": [1.15, 1]}
    )
    fig.patch.set_facecolor("white")
    scorer = meta.get("scorer") or "TOPAS scorer"
    fig.suptitle(
        f"{scorer} — depth dose", x=0.02, ha="left", fontsize=16, color=INK, weight="bold"
    )

    ax1.plot(xs, relative, color=BLUE, linewidth=2.2, marker="o", markersize=4)
    ax1.fill_between(xs, relative, color=BLUE, alpha=0.10)
    ax1.scatter([peak_x], [100], s=80, facecolors="white", edgecolors=ORANGE, linewidths=2.2, zorder=5)
    ax1.annotate(
        f"Bragg peak\n{peak_x:.1f} cm",
        xy=(peak_x, 100),
        xytext=(0.58, 0.74),
        textcoords="axes fraction",
        fontsize=10,
        color=ORANGE,
        weight="bold",
        arrowprops={"arrowstyle": "->", "color": ORANGE, "lw": 1.2},
    )
    ax1.set_xlabel("depth (cm)")
    ax1.set_ylabel("relative dose (%)")
    ax1.set_ylim(0, 108)
    ax1.set_title("Normalised profile", loc="left", color=INK, fontsize=11)
    _style(ax1)

    plotted_raw = [value if value > 0 else float("nan") for value in raw]
    ax2.plot(xs, plotted_raw, color=ORANGE, linewidth=2.0, marker="o", markersize=3.5)
    ax2.set_yscale("log")
    ax2.set_ylim(floor, max(positive) * 2 if positive else 1)
    ax2.set_xlabel("depth (cm)")
    ax2.set_ylabel(f"dose ({meta.get('unit') or 'Gy'})")
    ax2.set_title("Absolute dose (log scale)", loc="left", color=INK, fontsize=11)
    if any(value <= 0 for value in raw):
        ax2.text(
            0.02,
            0.04,
            "zero-dose bins are not drawn on a log axis",
            transform=ax2.transAxes,
            fontsize=8,
            color=MUTED,
        )
    _style(ax2)

    _footer(fig, meta, log_info)
    fig.tight_layout(rect=(0, 0.04, 1, 0.93))
    fig.savefig(png_path, format="png", dpi=160, facecolor="white", bbox_inches="tight")
    fig.savefig(svg_path, format="svg", facecolor="white", bbox_inches="tight")
    plt.close(fig)


def plot_heatmap(
    cells: list[tuple[float, float, float]],
    meta: dict,
    log_info: dict,
    x_label: str,
    y_label: str,
    png_path: Path,
    svg_path: Path,
) -> None:
    x_values = sorted({cell[0] for cell in cells})
    y_values = sorted({cell[1] for cell in cells})
    x_index = {value: index for index, value in enumerate(x_values)}
    y_index = {value: index for index, value in enumerate(y_values)}
    grid = [[float("nan")] * len(x_values) for _ in y_values]
    for x, y, value in cells:
        grid[y_index[y]][x_index[x]] = value
    dx = (x_values[-1] - x_values[0]) / max(1, len(x_values) - 1) if len(x_values) > 1 else 1.0
    dy = (y_values[-1] - y_values[0]) / max(1, len(y_values) - 1) if len(y_values) > 1 else 1.0
    extent = [
        x_values[0] - dx / 2,
        x_values[-1] + dx / 2,
        y_values[0] - dy / 2,
        y_values[-1] + dy / 2,
    ]

    fig, ax = plt.subplots(figsize=(10.8, 6.4))
    fig.patch.set_facecolor("white")
    image = ax.imshow(
        grid,
        origin="lower",
        aspect="auto",
        extent=extent,
        cmap="viridis",
        interpolation="nearest",
    )
    colorbar = fig.colorbar(image, ax=ax)
    colorbar.set_label(f"dose ({meta.get('unit') or 'Gy'})", color="#334155")
    colorbar.ax.tick_params(labelsize=9)
    ax.set_xlabel(x_label)
    ax.set_ylabel(y_label)
    ax.set_title(
        f"{meta.get('scorer') or 'TOPAS scorer'} — central slice",
        loc="left",
        fontsize=13,
        color=INK,
        weight="bold",
    )
    _style(ax)
    _footer(fig, meta, log_info)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(png_path, format="png", dpi=160, facecolor="white", bbox_inches="tight")
    fig.savefig(svg_path, format="svg", facecolor="white", bbox_inches="tight")
    plt.close(fig)


def plot_scalar(
    value: float,
    unit: str,
    meta: dict,
    log_info: dict,
    png_path: Path,
    svg_path: Path,
) -> None:
    fig, ax = plt.subplots(figsize=(10.8, 3.4))
    fig.patch.set_facecolor("white")
    ax.axis("off")
    ax.text(
        0.04,
        0.62,
        f"{value:.6g} {unit}".strip(),
        fontsize=38,
        color=BLUE,
        weight="bold",
        transform=ax.transAxes,
    )
    ax.text(
        0.04,
        0.36,
        f"{meta.get('scorer') or 'TOPAS scorer'} — integrated score",
        fontsize=14,
        color=INK,
        transform=ax.transAxes,
    )
    ax.text(
        0.04,
        0.22,
        "This scorer has no bins; TOPAS reports one integrated value.",
        fontsize=10,
        color=MUTED,
        transform=ax.transAxes,
    )
    _footer(fig, meta, log_info)
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    fig.savefig(png_path, format="png", dpi=160, facecolor="white", bbox_inches="tight")
    fig.savefig(svg_path, format="svg", facecolor="white", bbox_inches="tight")
    plt.close(fig)


def parse_log(text: str) -> dict:
    info: dict = {}
    match = re.search(r"Running TOPAS with (\d+) thread\(s\), seed (\d+)", text)
    if match:
        info["threads"] = int(match.group(1))
        info["seed"] = int(match.group(2))
    match = re.search(r"TOPAS, Tool for Particle Simulation \(Version ([0-9.]+)\)", text)
    if match:
        info["topas_version"] = match.group(1)
    match = re.search(r"Geant4 version Name:\s*([^\s]+)", text)
    if match:
        info["geant4_version"] = match.group(1)
    match = re.search(r"TOPAS exit code:\s*(\d+)", text)
    if match:
        info["exit_code"] = int(match.group(1))
    match = re.search(r"Geant4 data:\s*(.+)", text)
    if match:
        info["geant4_data"] = match.group(1).strip()
    source_matches = re.findall(
        r"Particle source (\w+): Total number of histories:\s*(\d+)", text
    )
    if source_matches:
        sources = [
            {"name": name, "histories": int(count)} for name, count in source_matches
        ]
        info["sources"] = sources
        info["histories"] = sum(source["histories"] for source in sources)
        active = [source for source in sources if source["histories"] > 0]
        info["source"] = (active or sources)[-1]["name"]
    match = re.search(r"Total:\s*User=([0-9.]+)s\s+Real=([0-9.]+)s", text)
    if match:
        info["elapsed_seconds"] = float(match.group(2))
    return info


def choose_primary(parsed: list[tuple[Path, dict, list]]) -> tuple[Path, dict, list]:
    if not parsed:
        raise ReportError("no CSV output files were found in the archive")

    def score(item: tuple[Path, dict, list]) -> tuple[int, int, float]:
        _path, _meta, rows = item
        n_axes = max((len(row[0]) for row in rows), default=0)
        varying = 0
        for axis in range(n_axes):
            if len({row[0][axis] for row in rows if axis < len(row[0])}) > 1:
                varying += 1
        maximum = max((row[1] for row in rows), default=0.0)
        return (varying, len(rows), maximum)

    return max(parsed, key=score)


def build_report(
    archive: Path,
    output_dir: Path,
    html_path: Path,
    profile_path: Path,
    summary_path: Path,
    png_path: Path,
    svg_path: Path,
) -> dict:
    extract_dir = output_dir / "extracted"
    extract_dir.mkdir(parents=True, exist_ok=True)
    extract_archive(archive, extract_dir)

    csv_paths = [
        path for path in sorted(extract_dir.rglob("*.csv")) if path.name not in METADATA_NAMES
    ]
    parsed = []
    for path in csv_paths:
        meta, rows = parse_topas_csv(path)
        if rows:
            parsed.append((path, meta, rows))
    primary_path, meta, data = choose_primary(parsed)

    log_path = extract_dir / "topas.log"
    log_info = parse_log(log_path.read_text(errors="replace")) if log_path.is_file() else {}

    n_axes = max((len(row[0]) for row in data), default=0)
    axis_names = list(meta.get("bins", {}).keys())
    if not axis_names:
        axis_names = ["X", "Y", "Z"][:n_axes] if n_axes else []
    axes = axis_names[:n_axes] if axis_names else [f"axis{i + 1}" for i in range(n_axes)]
    positions = _axis_positions(meta, data, axes)
    varying = [axis for axis in axes if len(positions[axis]["values"]) > 1]
    maximum = max((row[1] for row in data), default=0.0)
    total = sum(row[1] for row in data)
    warnings: list[str] = []

    profile_rows: list[dict] = []
    extra: dict = {}
    mode = "scalar"

    if len(varying) == 0:
        value = data[0][1] if data else 0.0
        unit = meta.get("unit") or ""
        plot_scalar(value, unit, meta, log_info, png_path, svg_path)
        profile_rows.append({"metric": "integrated_value", "value": value})
        extra = {"value": value, "unit": unit}
    elif len(varying) == 1:
        mode = "profile"
        axis = varying[0]
        position_info = positions[axis]
        width = position_info["width"]
        unit = position_info["unit"] or ""
        points = []
        for row in data:
            index = row[0][position_info["index"]]
            x = (index + 0.5) * width if width else float(index)
            points.append((x, row[1], _relative(row[1], maximum)))
        points.sort()
        peak_x, _peak_raw, _peak_rel = max(points, key=lambda point: point[1])
        plot_profile(points, meta, log_info, png_path, svg_path)
        for x, raw, relative in points:
            profile_rows.append(
                {
                    "position": round(x, 6),
                    "dose_gy": raw,
                    "relative_dose_pct": round(relative, 6),
                }
            )
        extra = {
            "axis": axis,
            "axis_unit": unit,
            "peak_position": peak_x,
            "peak_dose_gy": max(row[1] for row in data),
        }
    else:
        mode = "heatmap"
        if len(varying) >= 3:
            slice_axis = varying[-1]
            slice_info = positions[slice_axis]
            slice_index = slice_info["values"][len(slice_info["values"]) // 2]
            data = [row for row in data if row[0][slice_info["index"]] == slice_index]
            extra["slice_axis"] = slice_axis
            extra["slice_index"] = slice_index
            varying = varying[:-1]
        x_axis, y_axis = varying[0], varying[1]
        x_info, y_info = positions[x_axis], positions[y_axis]
        x_width, x_unit = x_info["width"], x_info["unit"]
        y_width, y_unit = y_info["width"], y_info["unit"]
        cells = []
        for row in data:
            x_index = row[0][x_info["index"]]
            y_index = row[0][y_info["index"]]
            x = (x_index + 0.5) * x_width if x_width else float(x_index)
            y = (y_index + 0.5) * y_width if y_width else float(y_index)
            cells.append((x, y, row[1]))
        plot_heatmap(cells, meta, log_info, x_info["label"], y_info["label"], png_path, svg_path)
        for x, y, raw in sorted(cells):
            profile_rows.append(
                {
                    "x": round(x, 6),
                    "y": round(y, 6),
                    "dose_gy": raw,
                    "relative_dose_pct": round(_relative(raw, maximum), 6),
                }
            )
        extra = {"x_axis": x_axis, "y_axis": y_axis, "x_unit": x_unit, "y_unit": y_unit}

    if log_info.get("exit_code") not in (None, 0):
        warnings.append("TOPAS log does not report exit code 0")
    if maximum <= 0:
        warnings.append("all scored values are zero")
    other_files = [path.name for path in csv_paths if path != primary_path]

    summary = {
        "status": "ok",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "archive": archive.name,
        "primary_csv": primary_path.name,
        "other_csv": other_files,
        "scorer": meta.get("scorer"),
        "component": meta.get("component"),
        "quantity": meta.get("quantity"),
        "unit": meta.get("unit"),
        "topas_version": meta.get("version"),
        "bins": meta.get("bins"),
        "bin_widths": meta.get("widths"),
        "rows": len(data),
        "mode": mode,
        "max_dose_gy": maximum,
        "total_dose_gy": total,
        "log": log_info,
        "warnings": warnings,
        **extra,
    }

    if mode == "scalar":
        fieldnames = ["metric", "value"]
    elif mode == "profile":
        fieldnames = ["position", "dose_gy", "relative_dose_pct"]
    else:
        fieldnames = ["x", "y", "dose_gy", "relative_dose_pct"]
    with open(profile_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(profile_rows)

    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    png_b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")
    html_path.write_text(render_html(summary, png_b64, profile_rows, mode), encoding="utf-8")
    return summary


def render_html(summary: dict, png_b64: str, profile_rows: list[dict], mode: str) -> str:
    scorer = html.escape(str(summary.get("scorer") or "TOPAS scorer"))
    component = html.escape(str(summary.get("component") or "—"))
    quantity = html.escape(str(summary.get("quantity") or "—"))
    unit = html.escape(str(summary.get("unit") or ""))
    log = summary.get("log", {})
    warnings = summary.get("warnings", [])
    banner = ""
    if warnings:
        banner = '<div class="warn"><strong>Checks</strong><ul>' + "".join(
            f"<li>{html.escape(item)}</li>" for item in warnings
        ) + "</ul></div>"
    if mode == "profile":
        heading = "Depth profile"
        explanation = (
            "The left panel is normalised to the highest bin. The distal maximum is "
            "the Bragg peak; the steep drop after it is the end of the proton range "
            "in this phantom. The right panel shows the same values on a log scale, "
            "which makes the distal falloff visible."
        )
    elif mode == "heatmap":
        heading = "Central slice"
        explanation = (
            "The map shows a central slice through the scored volume. Darker cells "
            "received more dose; the colour bar gives absolute dose."
        )
    else:
        heading = "Integrated score"
        explanation = (
            "This scorer has no spatial bins, so TOPAS reports one integrated value. "
            "Use a binned scorer to obtain a profile or map."
        )
    rows = []
    if mode == "profile":
        for row in profile_rows:
            rows.append(
                "<tr><td>{position:.2f}</td><td>{dose_gy:.6g}</td>"
                "<td>{relative_dose_pct:.1f}</td></tr>".format(**row)
            )
        table_head = (
            f"<tr><th>position ({html.escape(str(summary.get('axis_unit') or 'bin'))})</th>"
            f"<th>dose ({unit})</th><th>relative (%)</th></tr>"
        )
    elif mode == "heatmap":
        top = sorted(profile_rows, key=lambda row: row["dose_gy"], reverse=True)[:20]
        for row in top:
            rows.append(
                "<tr><td>{x:.2f}</td><td>{y:.2f}</td><td>{dose_gy:.6g}</td>"
                "<td>{relative_dose_pct:.1f}</td></tr>".format(**row)
            )
        table_head = f"<tr><th>x</th><th>y</th><th>dose ({unit})</th><th>relative (%)</th></tr>"
    else:
        for row in profile_rows:
            rows.append(
                f"<tr><td>{html.escape(str(row['metric']))}</td>"
                f"<td>{row['value']:.6g}</td></tr>"
            )
        table_head = "<tr><th>metric</th><th>value</th></tr>"
    meta_rows = [
        ("Scorer", scorer),
        ("Component", component),
        ("Quantity", quantity),
        ("Bins", html.escape(json.dumps(summary.get("bins") or {}, separators=(",", ": ")))),
        ("Histories", html.escape(str(log.get("histories", "—")))),
        ("Threads", html.escape(str(log.get("threads", "—")))),
        ("Seed", html.escape(str(log.get("seed", "—")))),
        ("TOPAS", html.escape(str(log.get("topas_version") or summary.get("topas_version") or "—"))),
        ("Geant4", html.escape(str(log.get("geant4_version") or "—"))),
        ("Exit code", html.escape(str(log.get("exit_code", "—")))),
    ]
    meta_html = "".join(
        f'<div class="fact"><span>{html.escape(label)}</span><strong>{value}</strong></div>'
        for label, value in meta_rows
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>TOPAS report — {scorer}</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ margin: 0; background: #f6f8fb; color: #0f172a;
         font: 14px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  main {{ max-width: 1120px; margin: 0 auto; padding: 32px 24px 56px; }}
  h1 {{ font-size: 24px; margin: 0 0 4px; }}
  .sub {{ color: #64748b; margin: 0 0 24px; }}
  .facts {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
            gap: 10px; margin: 0 0 22px; }}
  .fact {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px 12px; }}
  .fact span {{ display: block; color: #64748b; font-size: 12px; }}
  .fact strong {{ font-size: 15px; }}
  .panel {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 12px;
            padding: 16px; margin: 0 0 20px; }}
  .panel h2 {{ font-size: 15px; margin: 0 0 10px; }}
  .panel p {{ margin: 0 0 10px; color: #334155; }}
  .warn {{ border-left: 4px solid #d97706; background: #fffbeb; padding: 10px 14px;
           border-radius: 8px; margin: 0 0 20px; }}
  .warn ul {{ margin: 6px 0 0 18px; padding: 0; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
  th, td {{ text-align: left; padding: 6px 10px; border-bottom: 1px solid #eef2f7; }}
  th {{ color: #475569; font-weight: 600; background: #f8fafc; }}
  img {{ width: 100%; height: auto; display: block; border-radius: 6px; }}
  footer {{ color: #64748b; font-size: 12px; margin-top: 24px; }}
  code {{ background: #f1f5f9; padding: 1px 5px; border-radius: 4px; }}
</style>
</head>
<body>
<main>
  <h1>TOPAS dose report</h1>
  <p class="sub">{scorer} in {component} · generated {html.escape(str(summary.get("generated_at", "")))}</p>
  {banner}
  <div class="facts">{meta_html}</div>
  <section class="panel">
    <h2>{heading}</h2>
    <p>{explanation}</p>
    <img src="data:image/png;base64,{png_b64}" alt="TOPAS dose figure">
  </section>
  <section class="panel">
    <h2>Values</h2>
    <table>{table_head}{''.join(rows)}</table>
  </section>
  <section class="panel">
    <h2>Provenance</h2>
    <p>Source archive: <code>{html.escape(str(summary.get("archive", "")))}</code> ·
       primary file: <code>{html.escape(str(summary.get("primary_csv", "")))}</code> ·
       rows: {summary.get("rows", 0)}</p>
    <p>This report is generated from TOPAS output. It is a demonstration, not a
       clinical dose calculation. The physics list, source and scoring grid are
       defined by the run bundle; check the TOPAS log for details.</p>
  </section>
  <footer>Generated by the <code>opentopas_report</code> Galaxy tool. The PNG, SVG and
  normalised CSV are also available as separate Galaxy datasets.</footer>
</main>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="TOPAS transport TAR.GZ")
    parser.add_argument("--html", required=True, type=Path, help="HTML report output")
    parser.add_argument("--profile", required=True, type=Path, help="normalised profile CSV")
    parser.add_argument("--summary", required=True, type=Path, help="JSON summary")
    parser.add_argument("--png", required=True, type=Path, help="PNG figure")
    parser.add_argument("--svg", required=True, type=Path, help="SVG figure")
    args = parser.parse_args()

    if not args.input.is_file():
        print(f"ERROR: input archive not found: {args.input}", file=sys.stderr)
        return 2

    try:
        with tempfile.TemporaryDirectory(prefix="topas-report-") as tmp:
            summary = build_report(
                args.input,
                Path(tmp),
                args.html,
                args.profile,
                args.summary,
                args.png,
                args.svg,
            )
    except (ReportError, tarfile.TarError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    print(
        f"Wrote report for {summary['scorer']} ({summary['mode']}, "
        f"{summary['rows']} row(s), max {summary['max_dose_gy']:.6g} Gy)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
