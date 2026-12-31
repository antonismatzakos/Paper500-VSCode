"""Replay the three-day GPT paper pilot. No broker or API key needed."""

import argparse
import json
from .engine import LOCAL, build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--download', action='store_true', help='Fetch missing public history')
    report = build(parser.parse_args().download)
    path = LOCAL / 'report.json'
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
                   encoding='utf-8')
    tmp.replace(path)
    for name, result in report['results'].items():
        print(f"{name:10} {len(result['trades'])} trades | EUR {result['balance']:.2f}"
              f" | net {result['net']:+.2f} | cost {result['cost']:.2f}")
    print(path)


if __name__ == '__main__':
    main()
