# Module 3.3 — Module 4 Input Preparation

Add only the new Python and XML files and merge the new test-data directories. No published tools need replacement. Run one separated replicon per invocation, with chromosome and plasmid branches using the same algorithm. The reference GenBank, CDS and protein inputs must correspond to the selected replicon. The target protein FASTA comes from Prodigal. Use the existing ID lists manually, or connect the published Module 3 final CDS IDs output in a workflow. The original substring CDS selection, coordinate-fragment GenBank selection and protein ID matching are retained. The GenBank output is a subset of reference features, not a remapping to target coordinates.

Manual test from the tool directory:

```bash
D=test-data/module3_prepare_module4
python module3_prepare_module4_inputs.py --replicon-type chromosome --ref-cds "$D/reference_cds.fna" --ref-gb "$D/reference.gb" --ref-faa "$D/reference.faa" --target-faa "$D/target.faa" --ref-ids "$D/ref_ids.txt" --ref-only-ids "$D/ref_only_ids.txt" --reann-only-ids "$D/reann_only_ids.txt" --outdir /tmp/recap_m33_test
diff -qr "$D/expected" /tmp/recap_m33_test
```

Nine files matched the original Genome 08 archive byte for byte. QC reports 78 required, 77 recovered, 1 missing. QC is a per-replicon table rather than the original aggregate report; Galaxy history outputs replace the filesystem manifest. The test target FAA is the original Module 3.3 input-equivalent protein set, not the newer Galaxy Prodigal output. Actual Galaxy Prodigal and Module 3 output integration still needs validation. Plasmid export and the final-ID input mode need additional real-data validation. Planemo is not installed in the preparation environment.

```bash
planemo lint recap_prok_module2_metadata.xml recap_prok_module3_prepare_module4_inputs.xml
planemo test --conda_dependency_resolution recap_prok_module2_metadata.xml recap_prok_module3_prepare_module4_inputs.xml
```

## Pre-Planemo test coverage
The chromosome final-ID fixture is reconstructed from original ID lists; it is not an actual Galaxy final-ID export. Plasmid fixtures are synthetic and cover both input modes and empty exclusive protein sets. Their expected outputs were generated locally and are regression fixtures, not independent biological validation. Real plasmid and integrated Galaxy tests remain required.
