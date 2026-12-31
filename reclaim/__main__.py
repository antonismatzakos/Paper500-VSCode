"""Historical replay or periodic reconstruction of today's UTC session."""
import argparse
import json
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from bitvavo500.engine import digest
from intraday.market import get, candles
from paper import FIRST, DAY, HERE, utc
from .engine import BAR, normalize, session, summarize

LOCAL = HERE / 'local' / 'reclaim'
START = FIRST - 90*DAY


def save(path, data):
    with NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
        json.dump(data, f, allow_nan=False, separators=(',', ':'))
    Path(f.name).replace(path)


def load(day, end, download, cache=False):
    path = LOCAL / f'{day}.json'
    if cache and path.exists():
        return normalize(json.loads(path.read_text(encoding='utf-8')), day, end)
    if not download:
        raise ValueError('Run python -m reclaim --download first')
    query = f'candles?interval=1m&start={day*1000}&end={end*1000}&limit={(end-day)//60}'
    raw = get(query)
    rows = normalize(raw, day, end)
    if cache:
        save(path, raw)
    return rows


def verifier(download):
    checked = {}

    def fetch(t):
        if t not in checked:
            path = LOCAL / f'check-{t}.json'
            if path.exists():
                raw = json.loads(path.read_text(encoding='utf-8'))
            elif download:
                raw = get(f'candles?interval=5m&start={t*1000}&end={(t+300)*1000}&limit=1')
            else:
                raise ValueError('Missing verification range. Use --download.')
            row = candles(raw, 300, t+300, 1)[0]
            if not path.exists():
                save(path, raw)
            checked[t] = row
        return checked[t]

    return fetch, checked


def history(download):
    verify, checks = verifier(download)
    results, opens, closes, hashes = [], [], [], []
    for day in range(START, FIRST, DAY):
        rows = load(day, day+DAY, download, cache=True)
        hashes.append(digest([rows[t] for t in sorted(rows)]))
        results.append(session(rows, day, day+DAY, verify))
        opens.append(rows[day][1] if day in rows else None)
        closes.append(rows[day+DAY-60][4] if day+DAY-60 in rows else None)
    if digest(hashes) != ARCHIVE or digest(list(checks.values())) != VERIFY:
        raise ValueError('Public archive mismatch. Do not mix revised and original histories.')
    return dict(source='Bitvavo BTC-EUR', archive=ARCHIVE, sessions=results,
                periods=[summarize(results[a:b], opens[a], closes[b-1])
                         for a, b in ((0,90), (0,60), (60,90))])


def today():
    end = int(time.time())//BAR*BAR
    day = end//DAY*DAY
    if day == end:
        return dict(asof=utc(end), status='no_completed_bars')
    verify, _ = verifier(True)
    return dict(asof=utc(end), **session(load(day, end, True), day, end, verify))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--download', action='store_true')
    mode.add_argument('--today', action='store_true')
    parser.add_argument('--cycles', type=int, default=1)
    args = parser.parse_args()
    LOCAL.mkdir(parents=True, exist_ok=True)
    if args.today and 1 <= args.cycles <= 720:
        for i in range(args.cycles):
            if i:
                time.sleep(BAR-time.time()%BAR+3)
            result = today()
            save(LOCAL / 'today.json', result)
            print(result, flush=True)
    elif not args.today and args.cycles == 1:
        report = history(args.download)
        save(LOCAL / 'report.json', report)
        for period in report['periods']:
            print({k:v for k,v in period.items() if k != 'curve'})
    else:
        parser.error('Use --cycles 1..720 with --today')


VERIFY = 'db95c85eb5f9ae9564345374d6727070430eb62a84d82f158473fd4c7700cf8c'
ARCHIVE = '5c01f07eeb8e777bd43384dbcce22ddabdae3975acaf0f6cb715de0ba0c1b720'
if __name__ == '__main__':
    main()
