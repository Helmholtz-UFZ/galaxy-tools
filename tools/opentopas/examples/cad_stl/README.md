# CAD/STL builder example

A minimal OpenTOPAS deck for testing the separate-file bundle builder.

- `experiment.txt` — top-level parameter file
- `Aperture_cm.stl` — binary STL geometry

The deck uses `Ge/Aperture/InputFile = "Aperture_cm"` and
`FileFormat = "stl"`. The builder reads that stem and stages the uploaded file
as `Aperture_cm.stl`; TOPAS appends `.stl` itself.

The aperture is placed off the beam axis so the run is a deterministic geometry
and I/O smoke test, not an aperture physics validation. The water phantom gives
a non-zero `DoseToMedium` scalar for the report step. With the default Galaxy
workflow settings, 5,000 histories complete in a few seconds.

## Local smoke test

Upload both files to a Galaxy history, then run the builder workflow:

```text
OpenTOPAS builder end-to-end (build, validate, run, results, report)
```

Use `experiment.txt` as **Experiment parameter file** and `Aperture_cm.stl` as
**STL geometry**. Leave the include and asset archives empty.
