"""Bitvavo public candles, half-open UTC intervals, fixed stake from paper.py."""

import hashlib
import json
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import paper
from paper import BUDGET, CASH, DAY, END, FIRST, SLIP, START, STEP, utc

FEE = 0.0025
HISTORY = FIRST - 60 * DAY
HERE = Path(__file__).resolve().parent
LOCAL = paper.HERE / 'local' / 'bitvavo'
SOURCE = 'https://api.bitvavo.com/v2/BTC-EUR/candles'
VENUE = 'Bitvavo BTC-EUR 15m UTC'


def cutoff(now):
    return max(START, min(END, int(now) // DAY * DAY))


def check_bounds(start, end):
    if type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ValueError('Expected increasing integer UTC timestamps in seconds')
    if start % STEP or end % STEP:
        raise ValueError('Expected 15-minute boundaries')


def normalize(raw, start, end):
    check_bounds(start, end)
    if not isinstance(raw, list):
        raise ValueError('Invalid response')
    rows = []
    for r in raw:
        if (
            not isinstance(r, list)
            or len(r) != 6
            or type(r[0]) is not int
            or r[0] % (STEP * 1000)
        ):
            raise ValueError('Malformed or misaligned candle')
        t = r[0] // 1000
        if start <= t < end:
            if any(type(x) not in (str, int, float) for x in r[1:5]):
                raise ValueError('Invalid OHLC price')
            rows.append([t, *map(float, r[1:5])])
    rows.sort(key=lambda x: x[0])
    paper.check(rows)
    if rows[0][0] != start or rows[-1][0] + STEP != end:
        raise ValueError('Missing candles in ' + utc(start) + ' to ' + utc(end))
    return rows


def page(start, end):
    query = f'?interval=15m&start={start * 1000}&end={end * 1000}&limit={(end - start) // STEP}'
    for attempt in range(3):
        try:
            with urlopen(SOURCE + query, timeout=25) as response:
                return normalize(json.load(response), start, end)
        except (URLError, TimeoutError, json.JSONDecodeError):
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def download(start, end):
    check_bounds(start, end)
    rows = []
    while start < end:
        stop = min(end, start + 1440 * STEP)
        rows.extend(page(start, stop))
        start = stop
    return paper.check(rows)


def extend(saved, end):
    if not START <= end <= END or end % DAY:
        raise ValueError('Invalid UTC cutoff')
    if not saved:
        return download(START, end) if end > START else []
    paper.check(saved)
    last = saved[-1][0]
    if saved[0][0] != START or last + STEP > end or (last + STEP) % DAY:
        raise ValueError('Unexpected archive period')
    if last + STEP == end:
        return saved
    fresh = download(last, end)
    if fresh[0] != saved[-1]:
        raise ValueError('Bitvavo revised the last archived candle')
    return paper.check(saved + fresh[1:])


def digest(rows):
    return hashlib.sha256(paper.encoded(rows).encode()).hexdigest()


def save(path, rows):
    payload = {'venue': VENUE, 'rows': rows, 'sha256': digest(rows)}
    tmp = path.with_suffix('.tmp')
    tmp.write_text(paper.encoded(payload), encoding='utf-8')
    tmp.replace(path)


def load(path, start):
    data = json.loads(path.read_text(encoding='utf-8'))
    rows = paper.check(data['rows'])
    if data['venue'] != VENUE or rows[0][0] != start or data['sha256'] != digest(rows):
        raise ValueError('Wrong source, start time or checksum')
    return rows


def history():
    rows = load(HERE / 'btc_eur_15m.json', HISTORY)
    if rows[-1][0] + STEP != START:
        raise ValueError('Wrong historical window')
    return rows[:-672], rows[-672:]


def simulate(rows, fee=FEE):
    """Use only the original daily signal and reference prices. Reprice all fills."""
    if rows:
        paper.check(rows)
        if rows[0][0] % DAY or len(rows) % 96:
            raise ValueError('Expect whole UTC days')
    buy = (1 + SLIP) * (1 + fee)
    sell = (1 - SLIP) * (1 - fee)
    wallet = peak = CASH
    fees = cost = maxdd = 0.0
    trades, curve = [], []
    hold_qty = 0.0
    for i in range(0, len(rows), 96):
        day = rows[i : i + 96]
        # No overnight positions. The signal depends only on the day's OHLC.
        signals = paper.run(day)['trades'] if wallet > 450 else []
        if len(signals) > 1:
            raise ValueError('Baseline changed, expected at most one trade per day')
        entry = exit_bar = None
        if signals:
            ref = signals[0]
            entry, exit_bar = ref['entry_utc'], ref['exit_bar_utc']
        qty = 0.0
        for t, o, _, _, c in day:
            stamp = utc(t)
            if not hold_qty and t % DAY == 17 * STEP:
                hold_qty = CASH / (o * buy)
            if stamp == entry:
                qty = BUDGET / (o * buy)
                wallet -= BUDGET
            if stamp == exit_bar:
                a, z = ref['entry_ref'], ref['exit_ref']
                gross = (z - a) * qty
                net = z * sell * qty - BUDGET
                wallet += net + BUDGET
                fees += qty * fee * (a * (1 + SLIP) + z * (1 - SLIP))
                cost += gross - net
                trades.append(
                    dict(
                        ref,
                        btc=qty,
                        net=net,
                        gross=gross,
                        cost=gross - net,
                        balance=wallet,
                    )
                )
                qty = 0.0
            equity = wallet + qty * c * sell
            peak = max(peak, equity)
            maxdd = max(maxdd, 1 - equity / peak)
        if qty:
            raise ValueError('Open position at day end')
        curve.append([utc(t)[:10], wallet, hold_qty * c * sell])
    return {
        'days': len(curve),
        'balance': wallet,
        'net': wallet - CASH,
        'gross': wallet - CASH + cost,
        'fees': fees,
        'cost': cost,
        'maxdd': maxdd,
        'halted': wallet <= 450,
        'hold': curve[-1][2] if curve else CASH,
        'curve': curve,
        'trades': trades,
    }
