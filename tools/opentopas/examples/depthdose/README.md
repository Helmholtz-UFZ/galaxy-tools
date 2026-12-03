# Proton depth-dose showcase

A small, self-contained OpenTOPAS deck for demonstrating the Galaxy workflow.

- **Source:** built-in `So/Demo` proton beam, 169.23 MeV
- **Geometry:** 20 x 20 x 40 cm water box, 20 bins along Z
- **Scorer:** `DoseToMedium` in the phantom
- **Histories:** 5,000
- **Expected result:** a Bragg peak at about 19 cm depth, followed by a sharp
  distal falloff

Upload `depthdose.tgz` as the workflow input, or inspect `run.txt` first.

## Why EM physics only?

The deck sets `g4em-standard_opt0`, which keeps the run inside the compact
Geant4 dataset staged in this service container. A production proton
calculation needs a hadronic physics list and the matching datasets
(`G4NEUTRONHPDATA`, `G4ABLA`, `G4INCL`, `G4TENDL`). This showcase is about the
Galaxy workflow, not about a clinical proton transport model.

## Expected outputs

- `DepthDose.csv` — 20 binned dose values
- `OpenTOPAS report (HTML)` — figure and metadata
- `OpenTOPAS profile (PNG/SVG)` — the depth-dose figure
- `OpenTOPAS profile (normalised CSV)` — position, dose, relative dose
- `OpenTOPAS report summary` — JSON with the peak position and provenance

The report's left panel is normalised to the peak; the right panel shows the
same values on a log scale.
