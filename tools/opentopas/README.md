# OpenTOPAS

One Galaxy tool for OpenTOPAS 4.3 / Geant4 11.4.2:
[`opentopas.xml`](opentopas.xml), with [`opentopas.py`](opentopas.py) behind it.

## Inputs

* **Config files** - one or more TOPAS parameter files under any names, each
  included at the top level of the generated wrapper.
* **Data files** - optional typed inputs, repeatable for as many files as
  needed:
  * TOPAS include file (plain-text geometry/parameter include)
  * CAD geometry (STL or PLY; `TsCAD` basename)
  * DICOM patient (slices staged in a directory)
  * DICOM RT dose grid (file(s) staged in a directory)
  * Raw voxel image cube and XCAT metadata
  * Phase space (`.header` + `.phsp` staged under a base name)
  * Aperture and compensator milling data
  * Restored scorer results (`.csv` or `.binheader` + `.bin`)
  * TLE absorption coefficient table
  * Random seed state file
* **Random seed** (default 1), passed to `Ts/Seed`.
* **Number of particles** (optional), overriding every
  `So/.../NumberOfHistoriesInRun` (and `NumberOfHistoriesInRandomJob`) found in
  the deck; left empty, the config's own value is used.

Each data file has an optional **Name in config**. When left empty the uploaded
dataset name is used; if the config references a missing `includeFile` or a
`TsCAD` `InputFile` and only one matching uploaded file is present, it is
staged under the referenced name automatically.

The thread count is not a user input: the wrapper writes `Ts/NumberOfThreads`
from the job's `GALAXY_SLOTS` (falling back to 1), so Galaxy owns compute
allocation. Output parameters (`Sc/*/OutputFile`, `OutputType`, ...) are left
to the config.

Geant4 data comes from `TOPAS_G4_DATA_DIR` (or `/Applications/G4Data`); if that
directory is missing or empty, the tool falls back to `test-data/G4Data` beside
the script (`test-data.sh` downloads the compact set for CI).

## Outputs

* **OpenTOPAS outputs** - every file TOPAS wrote.
* **Scorer CSV** - the main scorer table with a header row
  (`x_bin,y_bin,z_bin,dose_to_medium_gy_sum`) so Galaxy can plot its columns;
  the unmodified file stays in the collection.
* **OpenTOPAS log** - `topas.log`, also echoed to the Galaxy job log.

## Demo and tests

Upload `test-data/proton_config.txt` as the config and `test-data/water_box.txt`
as a **TOPAS include file** data input (200 histories, Bragg peak ~19 cm). The
same two files are the tool test:

```bash
export TOPAS_G4_DATA_DIR=/path/to/G4Data    # Geant4 11.4.2
planemo lint . && planemo test .
```
