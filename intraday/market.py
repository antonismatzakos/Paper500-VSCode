"""Public Bitvavo data. All timestamps are UTC seconds except raw exchange responses."""
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from statistics import fmean
from urllib.request import urlopen

from bitvavo500.engine import SOURCE, digest

BASE = SOURCE.rsplit('/', 1)[0]
FRAMES = (240, 60, 15, 5, 2, 1)


def get(path):
    with urlopen(BASE + '/' + path, timeout=12) as response:
        return json.load(response)


def positive(x):
    v = float(x)
    if not math.isfinite(v) or v <= 0 or isinstance(x, bool):
        raise ValueError('Bad price or quantity')
    return v


def candles(raw, step, end, size):
    by_time = {}
    for ts, *values in raw:
        if type(ts) is not int or ts % (step * 1000):
            raise ValueError('Misaligned candle')
        t = ts // 1000
        if not end - size * step <= t < end:
            continue
        o, h, low, c, volume = map(positive, values)
        if t in by_time or not low <= min(o, c) <= max(o, c) <= h:
            raise ValueError('Duplicate or malformed candle')
        by_time[t] = [t, o, h, low, c, volume]
    if len(by_time) != size:
        raise ValueError(f'Gap in {step}s data ({len(by_time)}/{size})')
    return [by_time[t] for t in sorted(by_time)]


def fetch_bars(minutes, end, size):
    step = minutes * 60
    end = end // step * step
    name = f'{minutes // 60}h' if minutes >= 60 else f'{minutes}m'
    path = (f'candles?interval={name}&start={(end-size*step)*1000}'
            f'&end={end*1000}&limit={size}')
    return candles(get(path), step, end, size)


def aggregate(rows, minutes):
    start = (-rows[0][0] // 60) % minutes
    result = []
    for i in range(start, len(rows) - minutes + 1, minutes):
        group = rows[i:i+minutes]
        if any(r[0] != group[0][0] + j * 60 for j, r in enumerate(group)):
            raise ValueError('Incomplete candle')
        result.append([group[0][0], group[0][1], max(r[2] for r in group),
                       min(r[3] for r in group), group[-1][4], sum(r[5] for r in group)])
    return result


def pattern(rows):
    (_, a, _, _, b, _), (_, o, h, low, c, _) = rows[-2:]
    body = abs(c-o)
    top, bottom = h-max(o, c), min(o, c)-low
    if body <= .1 * (h-low):
        return 'Doji'
    if o <= b < a <= c:
        return 'Bullish engulfing'
    if c <= a < b <= o:
        return 'Bearish engulfing'
    if bottom >= 2*body and top <= body:
        return 'Hammer' if rows[-4][4] > b else 'Long lower wick'
    if top >= 2*body and bottom <= body:
        return 'Shooting star' if rows[-4][4] < b else 'Long upper wick'
    return 'None'


def ema(values, n):
    result = [values[0]]
    for x in values[1:]:
        result.append(result[-1] + 2/(n+1)*(x-result[-1]))
    return result


def study(rows):
    closes = [r[4] for r in rows]
    prev = rows[-21:-1]
    diff = [b-a for a, b in zip(closes[-15:-1], closes[-14:])]
    movement = sum(map(abs, diff))
    tr = [max(r[2], p)-min(r[3], p) for p, r in zip(closes[-15:-1], rows[-14:])]
    macd = [x-y for x, y in zip(ema(closes, 12), ema(closes, 26))]
    short, medium, long = [ema(closes, n)[-1] for n in (9, 21, 50)]
    trend = 'up' if short > medium > long else 'down' if short < medium < long else 'mixed'
    window = rows[-20:]
    vwap = sum(fmean(r[2:5])*r[5] for r in window) / sum(r[5] for r in window)
    support, resistance = min(r[3] for r in prev), max(r[2] for r in prev)
    action = ('breakout' if closes[-1] > resistance else 'breakdown'
              if closes[-1] < support else 'range')
    return dict(trend=trend, pattern=pattern(rows), structure=action,
                support=support, resistance=resistance, close=closes[-1],
                ema9=short, ema21=medium, ema50=long, vwap20=vwap,
                atr14=fmean(tr), volume_ratio=rows[-1][5]/fmean(r[5] for r in prev),
                rsi14=100*sum(max(0, d) for d in diff)/movement if movement else 50,
                macd_hist=macd[-1]-ema(macd, 9)[-1], bars=rows[-48:])


def micro(book, trades, now):
    bids, asks = [[(positive(p), positive(v)) for p, v in book[k]]
                  for k in ('bids', 'asks')]
    if (book['market'] != 'BTC-EUR' or not bids or not asks or bids[0][0] >= asks[0][0]
            or bids != sorted(bids, reverse=True) or asks != sorted(asks)):
        raise ValueError('Invalid order book')
    b, a = [sum(v for _, v in side) for side in (bids, asks)]
    volumes = {'buy': 0., 'sell': 0.}
    times = []
    if not trades or len({t['id'] for t in trades}) != len(trades):
        raise ValueError('Empty or repeated trades')
    for t in trades:
        times.append(t['timestamp']/1000)
        volumes[t['side']] += positive(t['amount'])
    if not 0 <= now-max(times) <= 60 or min(times) < now-600:
        raise ValueError('Stale trade sample')
    return dict(bid=bids[0][0], ask=asks[0][0], spread=asks[0][0]-bids[0][0],
                bid_volume=b, ask_volume=a, book_share=b/(a+b),
                trade_count=len(times), first_trade=min(times), last_trade=max(times),
                buy_share=volumes['buy']/sum(volumes.values()), **volumes)


def snapshot():
    cutoff = int(time.time()) // 120 * 120
    with ThreadPoolExecutor(5) as pool:
        mins = pool.submit(fetch_bars, 1, cutoff, 1440)
        slow = {n: pool.submit(fetch_bars, n, cutoff, 100) for n in (60, 240)}
        book = pool.submit(get, 'book?depth=10')
        ticks = pool.submit(get, 'trades?limit=100')
        rows, depth, trades = mins.result(), book.result(), ticks.result()
        series = {n: slow[n].result() if n in slow else aggregate(rows, n) for n in FRAMES}
    now = time.time()
    if now-cutoff >= 120:
        raise ValueError('New interval during collection')
    return dict(cutoff=cutoff, observed=now, micro=micro(depth, trades, now),
                frames={str(k): study(v) for k, v in series.items()},
                digest=digest([rows, series[60], series[240], depth, trades])), rows
