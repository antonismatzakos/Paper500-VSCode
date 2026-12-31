"""Offline cost filter experiment. --download requests only public, historical BTC/EUR."""

import argparse
import json
import math
import time
from statistics import fmean, pstdev
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.request import urlopen

import paper
from bitvavo500 import engine
from paper import CASH, DAY, SLIP, STEP, utc
from .compare import BARS, entries, replay, trade

LOCAL = paper.HERE / 'local' / 'research500'
PAGE = 15 * DAY
WINDOW = 90
END = engine.HISTORY
START = END - 12 * WINDOW * DAY
KEYS = ('reversion', 'filtered')
THRESHOLD = 2 * ((1 + engine.FEE) * (1 + SLIP) / ((1 - engine.FEE) * (1 - SLIP)) - 1)


def normalize_page(raw, start):
    """Keep actual gaps visible. Do not repair, interpolate or merge sources."""
    if not isinstance(raw, list) or not raw:
        raise ValueError('Missing page at ' + utc(start))
    rows = []
    for row in raw:
        if not isinstance(row, list) or len(row) != 6 or type(row[0]) is not int:
            raise ValueError('Invalid candle')
        t, rest = divmod(row[0], 1000)
        if rest or not start <= t < start + PAGE:
            raise ValueError('Wrong time or page')
        if any(type(x) not in (str, float, int) for x in row[1:]):
            raise ValueError('Invalid OHLCV')
        *prices, volume = map(float, row[1:])
        if not math.isfinite(volume) or volume < 0:
            raise ValueError('Invalid volume')
        paper.check([[t, *prices]])
        rows.append([t, *prices, volume])
    rows.sort()
    if any(a[0] == b[0] for a, b in zip(rows, rows[1:])):
        raise ValueError('Duplicate time in page at ' + utc(start))
    return rows


def fetch(start):
    params = f'?interval=15m&start={start*1000}&end={(start+PAGE)*1000}&limit=1440'
    for attempt in range(3):
        try:
            with urlopen(engine.SOURCE + params, timeout=25) as response:
                return json.load(response)
        except (URLError, TimeoutError, json.JSONDecodeError):
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def cached_page(path, start, download):
    if path.exists():
        data = json.loads(path.read_text(encoding='utf-8'))
        rows = normalize_page(data['raw'], start)
        if data['venue'] != engine.VENUE or data['sha256'] != engine.digest(rows):
            raise ValueError('Archive mismatch at ' + utc(start))
        return rows
    if not download:
        raise ValueError('Missing local archive. Run with --download first.')
    raw = fetch(start)
    rows = normalize_page(raw, start)
    data = dict(venue=engine.VENUE, raw=raw, sha256=engine.digest(rows))
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        tmp = Path(file.name)
    try:
        tmp.write_text(json.dumps(data, allow_nan=False), encoding='utf-8')
        path.hardlink_to(tmp)
    finally:
        tmp.unlink(missing_ok=True)
    return rows


def daily(rows, start, end):
    """Input is normalized, sorted and unique. Missing dates retain their calendar slot."""
    days = {t: [] for t in range(start, end, DAY)}
    for t, op, high, low, close, _ in rows:
        days[t - t % DAY].append([t, op, high, low, close])
    return [paper.check(day) if len(day) == BARS else None for day in days.values()]


def signals(day, slip):
    if day is None:
        return {}
    index = entries(day).get('reversion')
    if index is None:
        return {}
    buy = (1 + engine.FEE) * (1 + slip)
    sell = (1 - engine.FEE) * (1 - slip)
    # index is the next open. Freeze the condition at the preceding close.
    mean = sum(row[4] for row in day[index - 17:index - 1]) / 16
    close = day[index - 1][4]
    eligible = mean / close - 1 >= THRESHOLD
    fill = trade(day, index, buy, sell)
    result = {'reversion': fill}
    if eligible:
        result['filtered'] = fill
    return result


def features(day, index):
    """Four comparable intraday observations available at the signal close."""
    closes = [row[4] for row in day[:index]]
    close = closes[-1]
    prior = closes[-17:-1]
    return (index / BARS, close / closes[-5] - 1,
            close / fmean(prior) - 1, pstdev(prior) / fmean(prior))


def forecast(history, point):
    """Mean net EUR for 30 neighbours, with scales learned from past signals only."""
    if len(history) < 60:
        return None
    scales = [pstdev(col) or 1 for col in zip(*(x for x, _ in history))]

    def distance(item):
        return sum(((x - y) / scale)**2 for x, y, scale in zip(item[0], point, scales))

    return fmean(y for _, y in sorted(history, key=distance)[:30])


def learn(days, samples):
    history, log = [], []
    for day, sample in zip(days, samples, strict=True):
        if 'reversion' not in sample:
            continue
        point = features(day, entries(day)['reversion'])
        estimate = forecast(history, point)
        fill = sample['reversion']
        if estimate is not None and estimate > 0:
            sample['knn'] = fill
        log.append(dict(entry=fill['entry_utc'], exit=fill['exit_bar_utc'],
                        reason=fill['reason'], past=len(history), estimate=estimate,
                        taken='knn' in sample, hypothetical_net=fill['net']))
        # The next decision is on a later day, after this hypothetical exit.
        history.append((point, fill['net']))
    return log


def score(days, keys=KEYS):
    results = {}
    for key in keys:
        r = replay(days, [key] * len(days))
        trades = r.pop('trades')
        r['halt_day'] = trades[-1]['exit_bar_utc'][:10] if r['halted'] else None
        r.update(trades=len(trades), stops=sum(t['reason'] == 'stop' for t in trades))
        results[key] = r
    return results


def validate(rows):
    days = daily(rows, START, END)
    excluded = [utc(START + i * DAY)[:10] for i, d in enumerate(days) if d is None]
    samples = [signals(d, SLIP) for d in days]
    log = learn(days, samples)
    # Reserve two initial 90-day blocks for training. All three start fresh after them.
    warmup = 2 * WINDOW
    models = (*KEYS, 'knn')
    windows = []
    for i in range(0, len(days), WINDOW):
        period = days[i:i + WINDOW]
        if not any(period):
            raise ValueError('No complete days in window')
        windows.append(dict(first=utc(START + i * DAY)[:10],
                            last=utc(START + (i + WINDOW - 1) * DAY)[:10],
                            days=sum(d is not None for d in period),
                            **score(samples[i:i + WINDOW], models if i >= warmup else KEYS)))
    return dict(venue=engine.VENUE, ohlcv_sha256=engine.digest(rows),
                candles=len(rows), excluded=excluded, windows=windows,
                initial=CASH, stake=paper.BUDGET, fee=engine.FEE, slippage=SLIP,
                threshold=THRESHOLD,
                continuous=score(samples),
                model_test=score(samples[warmup:], models),
                decisions=[item for item in log if item['entry'] >= utc(START + warmup * DAY)],
                stress=score([signals(d, SLIP * 2) for d in days]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--download', action='store_true', help='Fetch missing pages only')
    args = cli.parse_args()
    folder = LOCAL / 'bitvavo-history'
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for start in range(START, END, PAGE):
        rows.extend(cached_page(folder / f'{start}.json', start, args.download))
    report = validate(rows)
    path = LOCAL / 'validation.json'
    with NamedTemporaryFile(dir=LOCAL, delete=False) as file:
        tmp = Path(file.name)
    try:
        tmp.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"{report['candles']} candles | {len(report['excluded'])} incomplete days excluded")
    for mode in ('continuous', 'stress', 'model_test'):
        for name, result in report[mode].items():
            print(f"{mode} {name} | {result['trades']} trades | net EUR {result['net']:+.2f}"
                  f" | drawdown {result['maxdd']:.2%} | halted {result['halted']}")
    print(path)


if __name__ == '__main__':
    main()
