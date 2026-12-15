# OpenTOPAS

One Galaxy tool for OpenTOPAS 4.3 / Geant4 11.4.2:
[`opentopas.xml`](opentopas.xml), with [`opentopas.py`](opentopas.py) behind it.

## Inputs

* **Config file** and **Geometry file**, both under any name.
* **Random seed** (default 1), passed to `Ts/Seed`.
* **Number of particles** (optional), overriding every
  `So/.../NumberOfHistoriesInRun` (and `NumberOfHistoriesInRandomJob`) found in
  the deck; left empty, the config's own value is used.

The thread count is not a user input: the wrapper writes `Ts/NumberOfThreads`
from the job's `GALAXY_SLOTS` (falling back to 1), so Galaxy owns compute
allocation. Output parameters (`Sc/*/OutputFile`, `OutputType`, ...) are left
to the config.

Geant4 data comes from `TOPAS_G4_DATA_DIR` (or `/Applications/G4Data`); if that
directory is missing or empty, the tool falls back to `test-data/G4Data` beside
the script (`test-data.sh` downloads the compact set for CI).

`<configfile>` writes `galaxy_run.txt` (`includeFile = <config>` and the seed);
the script appends the thread and particle overrides. The uploads are symlinked
into the run directory under their own names;
when the config names a geometry file that was not uploaded
(`includeFile = geometry.txt`, or an STL `TsCAD` `InputFile` stem), the geometry
upload takes that name. Geant4 data comes from `TOPAS_G4_DATA_DIR` or
`/Applications/G4Data`.

## Outputs

* **OpenTOPAS outputs** - every file TOPAS wrote.
* **Scorer CSV** - the main scorer table with a header row
  (`x_bin,y_bin,z_bin,dose_to_medium_gy_sum`) so Galaxy can plot its columns;
  the unmodified file stays in the collection.
* **OpenTOPAS log** - `topas.log`, also echoed to the Galaxy job log.

## Demo and tests

Upload `test-data/proton_config.txt` as the config and `test-data/water_box.txt`
as the geometry (200 histories, Bragg peak ~19 cm). The same two files are the
tool test:

```bash
export TOPAS_G4_DATA_DIR=/path/to/G4Data    # Geant4 11.4.2
planemo lint . && planemo test .
```
