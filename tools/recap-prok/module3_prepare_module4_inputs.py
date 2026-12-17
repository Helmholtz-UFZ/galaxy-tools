#!/usr/bin/env python3
"""Export Module 4 inputs using the original Module 3 export rules."""
import argparse
import csv
import re
import shutil
from pathlib import Path


def records(path):
    block = []
    with open(path) as handle:
        for line in handle:
            if line.startswith('>') and block:
                yield block[0][1:].strip(), block
                block = []
            block.append(line)
        if block:
            yield block[0][1:].strip(), block


def select(path, out, predicate, wrap=False):
    count = 0
    with open(out, 'w') as handle:
        for header, block in records(path):
            if predicate(header):
                count += 1
                if wrap:
                    seq = ''.join(x.strip() for x in block[1:])
                    handle.write('>' + header + '\n')
                    handle.writelines(
                        seq[i:i + 60] + '\n' for i in range(0, len(seq), 60))
                else:
                    handle.writelines(block)
    return count


def clean(value):
    return re.sub(r'^cds-', '', value.strip())


def ids(path):
    return {clean(x) for x in Path(path).read_text().splitlines() if x.strip()}


def mapped_genbank(path, out, coords):
    feature = re.compile(r'^     (\S+)\s+(.+)')
    inside = keep = False
    block = []
    count = 0
    with open(path) as inp, open(out, 'w') as dst:
        for line in inp:
            if line.startswith('FEATURES'):
                inside = True
                dst.write(line)
            elif line.startswith('ORIGIN'):
                if keep:
                    dst.writelines(block)
                inside = keep = False
                block = []
                dst.write(line)
            elif not inside:
                dst.write(line)
            else:
                m = feature.match(line)
                if m:
                    if keep:
                        dst.writelines(block)
                    block = [line]
                    kind, loc = m.groups()
                    keep = kind == 'source' or (
                        kind in ('gene', 'CDS') and any(
                            x in coords
                            for x in re.findall(r'\d+\.\.\d+', loc)))
                    count += int(keep and kind == 'CDS')
                else:
                    block.append(line)
    if not count:
        raise ValueError('No CDS kept in mapped GenBank')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('ref-cds', 'ref-gb', 'ref-faa', 'target-faa', 'outdir'):
        p.add_argument('--' + name, required=True)
    for name in ('ref-ids', 'ref-only-ids', 'reann-only-ids', 'final-ids'):
        p.add_argument('--' + name)
    p.add_argument('--replicon-type',
                   choices=['chromosome', 'plasmid'], required=True)
    a = p.parse_args()
    o = Path(a.outdir)
    o.mkdir(parents=True, exist_ok=True)
    if a.final_ids:
        with open(a.final_ids) as handle:
            rows = list(csv.DictReader(handle, delimiter='\t'))
        ref = {clean(r['cds_id']) for r in rows if r['source'] == 'REF'}
        only = {clean(r['cds_id']) for r in rows if r['class'] == 'REF_ONLY'}
        reann = {clean(r['cds_id']) for r in rows if r['class'] == 'PRO_ONLY'}
    elif all((a.ref_ids, a.ref_only_ids, a.reann_only_ids)):
        ref, only, reann = ids(a.ref_ids), ids(
            a.ref_only_ids), ids(a.reann_only_ids)
    else:
        p.error('Provide final CDS IDs or all three ID lists')
    (o / 'ref_ids.txt').write_text(''.join(x + '\n' for x in sorted(ref)))
    if not select(a.ref_cds, o / 'mapped_cds.fna',
                  lambda h: any(x in h for x in ref)):
        p.error('No mapped CDS records extracted')
    locations = [
        x for h, _ in records(o / 'mapped_cds.fna')
        for x in re.findall(r'\[location=([^\]]+)\]', h)
    ]
    (o / 'locations.txt').write_text(''.join(x + '\n' for x in locations))
    mapped_genbank(
        a.ref_gb, o / 'mapped.gb',
        {x for loc in locations for x in re.findall(r'\d+\.\.\d+', loc)})
    shutil.copyfile(a.target_faa, o / 'target.faa')
    if not select(a.ref_faa, o / 'mapped.faa',
                  lambda h: h.split()[0] in ref, True):
        p.error('No mapped reference proteins extracted')
    select(a.ref_faa, o / 'ref_only.faa', lambda h: h.split()[0] in only, True)
    select(
        a.target_faa, o / 'reann_only.faa',
        lambda h: h.split()[0] in reann or any(
            x in reann for x in re.split(r'[^A-Za-z0-9_.-]+', h)))
    recovered = {h.split()[0] for h, _ in records(o / 'ref_only.faa')}
    (o / 'recovered_ref_only_ids.txt').write_text(
        ''.join(x + '\n' for x in sorted(recovered)))
    (o / 'qc.tsv').write_text(
        'required_ref_only_ids\tfound_in_reference_faa\t'
        'missing_from_reference_faa\n'
        + f'{len(only)}\t{len(recovered)}\t'
        f'{max(0, len(only) - len(recovered))}\n')


if __name__ == '__main__':
    main()
