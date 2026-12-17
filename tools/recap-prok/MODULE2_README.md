# Module 2 — Metadata Preparation

Add the Python and XML files alongside the existing RECAP-PROK Galaxy tools. Merge the new test-data/module2 directory without replacing existing files. Native Galaxy Prodigal, CheckM2 and GTDB-Tk remain separate workflow steps. Run the same metadata tool per separated replicon; both types can be processed in separate workflow branches. The metadata key for existing GenBank reconstruction is the FASTA identifier or supplied Genome ID.

Example: `python module2_build_metadata.py --fna target.fna --replicon-type chromosome --checkm2 quality.tsv --gtdbtk taxonomy.tsv --out metadata.tsv`.

The 33-column original schema and completeness-minus-contamination formula are retained. GC is calculated as (G+C)/sequence length. Unknown fields are NA, recognized as missing by the existing GenBank tool. The user selects replicon type and ensures that reports belong to the supplied sequence; size/count and report-name checks cannot establish sequence identity. Optional host/strain/assembly values are user supplied. Topology and translation table remain parameters of existing downstream tools. No replication-origin inference is performed.

Tests: real separated Genome 08 FASTAs, synthetic matching report fixtures (parser tests only), and real combined-genome CheckM2 report (expected rejection). Expected TSVs are generated regression fixtures, not independently established biological ground truth. Local CLI tests and XML parsing passed; Planemo/Galaxy execution and integrated workflow remain untested. The actual combined-genome GTDB-Tk report is retained for reference, not used as chromosome-only evidence. Obtain matching separated-chromosome reports for biological validation.

Real Galaxy separated chromosome reports (Galaxy37 GTDB-Tk and Galaxy40 CheckM2) are now included as galaxy_gtdbtk.tsv and galaxy_checkm2.tsv, with galaxy_expected.tsv and an additional XML regression test. Local CLI chromosome and plasmid regression checks passed. Planemo remains pending.
