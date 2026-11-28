#!/usr/bin/env python
"""Copy the reference data bundled with HVRLocator into a data table folder.

HVRLocator distributes two data files together with its code:

- ``ecoli.fa``: the full-length *E. coli* 16S rRNA gene (J01859.1) that query
  sequences are aligned to,
- ``rf_model.pkl``: the Random Forest model that predicts primer presence.

Both are CC0-1.0 licensed (see the LICENSE file for the .pkl and .fa files in
the upstream repository). The conda package installs them to
``$PREFIX/share/hvrlocator`` and ``ecoli.fa`` additionally next to
``hvrlocator.py``, because upstream looks for it there when ``--ecoli`` is not
given. This script locates them and copies them into the extra files path of
the data manager output, which the data manager then moves into
``$GALAXY_DATA_MANAGER_DATA_PATH``.
"""

import argparse
import os
import shutil
import sys

DATA_FILES = ('ecoli.fa', 'rf_model.pkl')


def candidate_dirs():
    """Yield the directories that may contain the data files, best first."""
    try:
        import hvrlocator
    except ImportError:
        pass
    else:
        yield os.path.dirname(os.path.abspath(hvrlocator.__file__))
    # conda package layout
    yield os.path.join(sys.prefix, 'share', 'hvrlocator')
    # venv/pip installation where the data files are package data
    for prefix in (sys.prefix, sys.base_prefix):
        for lib in ('lib', 'lib64', 'Lib'):
            yield os.path.join(prefix, lib, 'share', 'hvrlocator')


def find_data_dir():
    checked = []
    for directory in candidate_dirs():
        directory = os.path.abspath(directory)
        if directory in checked:
            continue
        checked.append(directory)
        if all(os.path.isfile(os.path.join(directory, f)) for f in DATA_FILES):
            return directory
    sys.exit(
        'Could not find the HVRLocator reference data ({}). Looked in:\n{}'.format(
            ', '.join(DATA_FILES), '\n'.join('  ' + d for d in checked)
        )
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('target', help='output directory (extra files path of the data manager output)')
    args = parser.parse_args(argv)

    source = find_data_dir()
    os.makedirs(args.target, exist_ok=True)
    for name in DATA_FILES:
        shutil.copyfile(os.path.join(source, name), os.path.join(args.target, name))
        print('copied {}'.format(os.path.join(args.target, name)))
    print('hvrlocator reference data taken from {}'.format(source))


if __name__ == '__main__':
    main()
