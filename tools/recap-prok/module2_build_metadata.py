#!/usr/bin/env python3
"""Prepare target-only RECAP-PROK metadata for one separated replicon."""
import argparse
import csv
import math
import re

COLUMNS = (
    ('Replicon_accession Replicon_accession_norm Host Dataset Inf '
     'Replicon_set Replicon_role annotation_consistency paired_conflict_id '
     'conflict_type Genome_ID Strain NCBI_RefSeq_assembly Genome_size_bp GC '
     'Original_Publication_Date Assembly_release_date '
     'Annotation_last_modified '
     'Source Description').split()
    + ['Replication origins']
    + ('Re-annotation_Date Notes Domain Phylum Class Order Family Genus '
       'Species Completeness Contamination Quality_score').split()
)
RANKS = dict(
    zip('dpcofgs', 'Domain Phylum Class Order Family Genus Species'.split()))


def fasta(path):
    header = None
    parts = []
    with open(path, encoding='utf-8') as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            if line.startswith('>'):
                if header is not None:
                    raise ValueError(
                        'Multiple nucleotide sequences detected. Provide '
                        'individually separated replicons; see RECAP-PROK '
                        'Module 2, Step 2 (plasmid evidence).')
                header = line[1:].strip()
            else:
                if header is None:
                    raise ValueError('Invalid FASTA: missing header')
                parts.append(line.upper())
    seq = ''.join(parts)
    if not header or not seq or re.search('[^ACGTRYSWKMBDHVN]', seq):
        raise ValueError('Expected one nonempty nucleotide FASTA record')
    return header.split()[0], header, seq


def report(path, key_column, key, required):
    with open(path, encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle, delimiter='\t')
        if not set([key_column] + required).issubset(reader.fieldnames or []):
            raise ValueError(f'Invalid report columns: {path}')
        rows = list(reader)
    selected = [r for r in rows if r[key_column] == key] if key else rows
    if len(selected) != 1:
        raise ValueError(
            f'Expected exactly one report row in {path}; '
            'specify its exact sample name')
    return selected[0]


def build(args):
    accession, header, seq = fasta(args.fna)
    row = dict.fromkeys(COLUMNS, 'NA')
    row.update(Replicon_accession=accession,
               Replicon_accession_norm=re.sub(r'\.\d+$', '', accession),
               Dataset='Re-annotated', Genome_ID=args.genome_id or accession,
               Host=args.host or 'NA', Strain=args.strain or 'NA',
               NCBI_RefSeq_assembly=args.assembly or 'NA',
               Replicon_set=('bacterial_genome'
                             if args.replicon_type == 'chromosome'
                             else 'plasmid_sequences'),
               Replicon_role=args.replicon_role or args.replicon_type,
               Genome_size_bp=str(len(seq)),
               GC=f'{(seq.count("G") + seq.count("C")) / len(seq):.6f}',
               Description=header, Source='Target FASTA')
    if args.replicon_type == 'plasmid' and (args.checkm2 or args.gtdbtk):
        raise ValueError(
            'Do not supply chromosome quality or taxonomy '
            'reports for a plasmid')
    if (args.replicon_type == 'chromosome'
            and not (args.checkm2 and args.gtdbtk)):
        raise ValueError(
            'Chromosomes require matching CheckM2 and GTDB-Tk reports')
    if args.checkm2:
        qc = report(args.checkm2, 'Name', args.checkm2_sample,
                    ['Completeness', 'Contamination',
                     'Genome_Size', 'Total_Contigs'])
        if int(qc['Genome_Size']) != len(seq) or int(qc['Total_Contigs']) != 1:
            raise ValueError(
                'CheckM2 report does not match the separated target '
                'FASTA (size or contig count)')
        c, t = float(qc['Completeness']), float(qc['Contamination'])
        if (not math.isfinite(c) or not math.isfinite(t)
                or not 0 <= c <= 100 or t < 0):
            raise ValueError('Invalid CheckM2 quality values')
        row.update(
            Completeness=f'{c:.3f}', Contamination=f'{t:.3f}',
            Quality_score=f'{c - t:.3f}')
        row['Source'] += '; CheckM2'
    if args.gtdbtk:
        tax = report(args.gtdbtk, 'user_genome',
                     args.gtdbtk_sample, ['classification'])
        if (args.checkm2 and qc['Name'] != tax['user_genome']
                and not (args.checkm2_sample and args.gtdbtk_sample)):
            raise ValueError(
                'Report sample names differ; explicitly select both '
                'corresponding sample names')
        for item in tax['classification'].split(';'):
            prefix, sep, value = item.strip().partition('__')
            if sep and prefix in RANKS:
                row[RANKS[prefix]] = value.strip() or 'NA'
        row['Source'] += '; GTDB-Tk'
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fna', required=True)
    p.add_argument('--replicon-type', required=True,
                   choices=['chromosome', 'plasmid'])
    p.add_argument('--out', required=True)
    for name in ['genome-id', 'host', 'strain', 'assembly',
                 'replicon-role', 'checkm2-sample', 'gtdbtk-sample']:
        p.add_argument('--' + name, default='')
    p.add_argument('--checkm2')
    p.add_argument('--gtdbtk')
    args = p.parse_args()
    try:
        row = build(args)
        with open(args.out, 'w', encoding='utf-8', newline='') as handle:
            writer = csv.DictWriter(
                handle, fieldnames=COLUMNS, delimiter='\t',
                lineterminator='\n')
            writer.writeheader()
            writer.writerow(row)
    except (ValueError, OSError, TypeError, KeyError) as exc:
        p.exit(1, f'ERROR: {exc}\n')


if __name__ == '__main__':
    main()
