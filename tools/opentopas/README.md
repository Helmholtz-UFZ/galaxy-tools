# OpenTOPAS

One Galaxy tool for OpenTOPAS 4.3 / Geant4 11.4.2:
[`opentopas.xml`](opentopas.xml), with [`opentopas.py`](opentopas.py) behind it.

## Inputs

* **Config file** and **Geometry file**, both under any name.
* **Random seed** (default 1), passed to `Ts/Seed`.

Compute parameters are not user inputs: the generated wrapper pins
`Ts/NumberOfThreads = 1` so the job owns thread allocation (Galaxy can tie it
to requested resources later, for example from the particle count).

`<configfile>` writes `galaxy_run.txt` (`includeFile = <config>` plus the thread
pin and the seed). The uploads are symlinked into the run directory under their own names;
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
