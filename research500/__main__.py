"""Compare fixed rules on one source of historical BTC/EUR 15-minute candles."""

import argparse
import csv
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

import paper
from bitvavo500 import engine
from .compare import compare

LOCAL = paper.HERE / 'local' / 'research500'
HEADER = ['venue', 'pair', 'utc_seconds', 'open', 'high', 'low', 'close', 'volume']


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as file:
        reader = csv.reader(file, strict=True)
        if next(reader, None) != HEADER:
            raise ValueError('Expected columns ' + ','.join(HEADER))
        rows, venue = [], None
        for source, pair, stamp, op, high, low, close, volume in reader:
            if not source.strip() or pair != 'BTC/EUR' or (venue and source != venue):
                raise ValueError('Expected one venue and BTC/EUR')
            venue = source
            volume = float(volume)
            if not math.isfinite(volume) or volume < 0:
                raise ValueError('Invalid volume')
            rows.append([int(stamp), *map(float, (op, high, low, close))])
    return venue, paper.check(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', type=Path, help='One venue, see research500/README.md')
    parser.add_argument('--fee-bps', type=float, help='Per side. Required with --csv only')
    args = parser.parse_args()
    if bool(args.csv) != (args.fee_bps is not None):
        parser.error('Use --csv and --fee-bps together')
    try:
        if args.csv:
            venue, rows = read_csv(args.csv)
            fee = args.fee_bps / 10000
        else:
            rows, _ = engine.history()
            venue, fee = 'Bitvavo', engine.FEE
        report = compare(rows, fee)
    except (OSError, ValueError, csv.Error, OverflowError) as error:
        parser.error(str(error))
    report.update(venue=venue, pair='BTC/EUR', interval='15m', ohlc_sha256=engine.digest(rows))
    content = json.dumps(report, indent=2, allow_nan=False)
    LOCAL.mkdir(parents=True, exist_ok=True)
    path = LOCAL / ('imported.json' if args.csv else 'history.json')
    if args.csv and args.csv.resolve() == path.resolve():
        parser.error('Input and report must be different files')
    with NamedTemporaryFile(dir=LOCAL, delete=False) as file:
        tmp = Path(file.name)
    try:
        tmp.write_text(content, encoding='utf-8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    print(f'{venue} BTC/EUR | 15m UTC | EUR | through {report["last_day"]}')
    for label in ('full', 'walk_forward'):
        if label not in report:
            continue
        part = report[label]
        print(f'{label} | {part["days"]} days | cash {part["cash"]:.2f} | '
              f'hold stake {part["hold_stake"]:.2f} | hold full {part["hold_full"]:.2f}')
        for name, result in part['results'].items():
            print(f'{name:10} {len(result["trades"]):3} trades | net {result["net"]:+7.2f} | '
                  f'cost {result["cost"]:6.2f} | balance {result["balance"]:.2f} | '
                  f'max DD {result["maxdd"]:.2%}')
    print(path)


if __name__ == '__main__':
    main()
