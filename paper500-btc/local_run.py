"""Reproduce the Kraken simulation without modifying the tracked seed report."""
import argparse
import json
from shutil import copyfile

import paper


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--update', action='store_true', help='Fetch completed UTC days from Kraken')
    args = cli.parse_args()
    folder = paper.HERE / 'local'
    folder.mkdir(exist_ok=True)
    report = folder / 'Paper500.html'
    if not report.exists():
        copyfile(paper.REPORT, report)
    if args.update:
        result = paper.update(report)
    else:
        result = paper.write(paper.read_report(report), report)
    print(json.dumps(result, indent=2))
    print(report)


if __name__ == '__main__':
    main()
