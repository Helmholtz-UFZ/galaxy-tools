# OpenTOPAS

OpenTOPAS is the open-source TOPAS code base maintained at
<https://github.com/OpenTOPAS/OpenTOPAS>. These wrappers target OpenTOPAS 4.3
and Geant4 11.4.2. OpenTOPAS is a separate product from TOPASMC; do not use
the TOPASMC 3.9 / Geant4 10.07 data set with these tools.

## Tools

| Tool | Role |
|---|---|
| `opentopas_bundle_build` | Build a run bundle from separate experiment, STL geometry and include/asset inputs |
| `opentopas_setup_validate` | Validate and normalise a run bundle; resolve the `includeFile` graph and report scorer/source metadata |
| `opentopas_run` | Run OpenTOPAS 4.3 headlessly with Galaxy-controlled threads and seed; return a transport archive and log |
| `opentopas_results` | Debundle the transport archive into a Galaxy list collection, `summary.csv`, `manifest.json` and the log |
| `opentopas_report` | Build an HTML report, standalone PNG/SVG figures, a normalised profile CSV and a JSON summary |

The workflow examples are
[`workflows/opentopas_end_to_end.ga`](workflows/opentopas_end_to_end.ga) for an
existing bundle and
[`workflows/opentopas_builder_end_to_end.ga`](workflows/opentopas_builder_end_to_end.ga)
for building from files.

## Run bundle contract

The unit of work is a TAR.GZ (or ZIP for validation) with a top-level parameter
file, normally `run.txt`:

```text
<archive root>/
  run.txt                 # top-level parameter file
  <include files>         # referenced by includeFile = ...
  <DICOM directory>/      # optional
  <phase-space file>      # optional
```

`opentopas_setup_validate` accepts ZIP or TAR.GZ and emits a deterministic
TAR.GZ with `run.txt` at the root. `opentopas_run` consumes that TAR.GZ and
returns a transport TAR.GZ containing only new or changed files plus
`topas.log`. `opentopas_results` and `opentopas_report` both consume the
transport archive.

The archive contract is deliberate: OpenTOPAS parameter files can include each
other by relative filename, so the bundle is the smallest reproducible unit
that preserves names and cross-references. The include namespace is the bundle
root, because TOPAS opens `includeFile` relative to the process working
directory: write `includeFile = "sub/materials.txt"`, not `"materials.txt"`
from inside `sub/`. It is the same pattern used by the metaMDBG and chewBBACA
tool suites: the archive is the project context, not a replacement for Galaxy
datasets.

## Building a bundle from files

`opentopas_bundle_build` is the authoring front-end for the archive contract. It
takes separate Galaxy datasets and writes the same normalised TAR.GZ:

| Input | Required | Purpose |
|---|---|---|
| `experiment` | yes | Top-level OpenTOPAS parameter file; staged as `run.txt` |
| `geometry` | no | STL geometry; use the suite's `stl` datatype, with `binary`, `data` or `txt` as fallbacks |
| `geometry_stem` | no | Optional override for the deck's `TsCAD` stem |
| `includes` | no | TAR.GZ/ZIP of include files and other assets |
| `assets` | no | TAR.GZ/ZIP of DICOM directories or phase-space files |

Outputs are the `bundle` (TAR.GZ) and a `build_report` (JSON) that records the
experiment's original name, every input-to-archive mapping with SHA-256, the
detected STL format, warnings, errors and the output checksum.

**STL stem rule.** `TsCAD` treats `Ge/.../InputFile` as a stem and appends
`.stl` (`TsCADComponent.cc:211`). With `InputFile = "phantom"` and an uploaded
STL, the builder stages `phantom.stl`; the deck is not rewritten. An
`InputFile` that already ends in `.stl` is rejected, because TOPAS would open
`phantom.stl.stl`. A deck with one distinct STL stem is required: zero STL
components mean no geometry is staged, and several distinct stems are rejected
in favour of a prepared archive.

**Include layout.** TOPAS opens `includeFile` values relative to the working
directory, which the run tool sets to the bundle root. Write include specs from
the root, for example `includeFile = "sub/materials.txt"`, and keep the files at
that relative path in the `includes` archive. The builder preserves nested paths
and rejects collisions between inputs.

**STL datatype.** STL geometry uses Galaxy's built-in `stl` datatype, which is
part of the standard datatypes configuration. The builder keeps `binary`, `data`
and `txt` as fallbacks so imported datasets and existing tests continue to work.
No custom datatype registration is required.

**Limitations.** A single top-level directory in an input archive is stripped
(the same rule as the validator); wrap a DICOM tree in an extra directory, or
include a second top-level entry, if its directory name must survive. Multi-STL
decks and collection-based DICOM input are not supported yet.

## CAD/STL example

`examples/cad_stl/` contains a self-contained builder example:

- `experiment.txt` — top-level parameter file
- `Aperture_cm.stl` — binary STL geometry

Run the builder workflow with `experiment.txt` as the experiment and
`Aperture_cm.stl` as the STL geometry. The deck exercises the `TsCAD` stem rule
and produces a non-zero scalar dose in the report. It is an I/O and geometry
smoke test, not an aperture physics validation.

## Container and data

`opentopas_run` uses the pinned
`opentopas/opentopas:v4.3.0-geant4-11.4.2` image. The image does not include
the Geant4 data files. Provide the matching Geant4 11.4.2 data in one of these
ways:

1. mount it at `/Applications/G4Data`;
2. set `TOPAS_G4_DATA_DIR` in the job environment;
3. pass a TAR.GZ of the data directories as **Geant4 data archive**;
4. set **Geant4 data directory** to another path inside the container.

The compact EM-only set used by the showcase is `G4EMLOW8.8`,
`G4PARTICLEXS4.2`, `G4ENSDFSTATE3.0`, `G4SAIDDATA2.0` and `G4PII1.3`.
Hadronic decks additionally need `G4NDL`, `G4ABLA`, `G4INCL` and `G4TENDL`.

## Testing

The validator, builder, results and report tests use small committed fixtures.
The run test needs the Geant4 data archive, so it is generated by `test-data.sh`:

```bash
cd tools/opentopas
./test-data.sh
```

This creates `test-data/G4Data.tgz`, which is ignored by Git. Then:

```bash
planemo lint .
planemo shed_lint --tools --ensure_metadata --urls .
planemo test --biocontainers .
```

The run test uses a 10-history `batchjob1` fixture, so it is a smoke test, not
a physics validation.

## Showcase

`examples/depthdose/` contains the 169.23 MeV proton depth-dose deck used for
the Galaxy showcase. It runs with the compact EM data set and produces a Bragg
peak at about 19 cm. The exported report is illustrative, not a clinical dose
calculation.

## Design note: separate experiment text and STL geometry

`opentopas_bundle_build` implements the builder described in
[`consulting/OpenTOPAS_Bundle_Builder_Design.md`](../../../OpenTOPAS/consulting/OpenTOPAS_Bundle_Builder_Design.md).
It accepts an experiment file, an optional STL, and optional include/asset
archives, then emits the same TAR.GZ contract. The archive-only path remains
valid for imported bundles and large prepared data sets.

## Integration status

This directory is a local integration into the UFZ galaxy-tools repository.
It has not been pushed or published to the ToolShed yet. The five tools are
named `opentopas_*` to keep them distinct from TOPASMC.
