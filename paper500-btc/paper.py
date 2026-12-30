"""BTC/EUR paper replay. Public OHLC only. Python 3.10+ and standard library."""
import argparse
import csv
import hashlib
import json
import math
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPORT = HERE / 'Paper500.html'
URL = 'https://api.kraken.com/0/public/OHLC?pair=XBTEUR&interval=15'
UTC = timezone.utc
DAY, STEP = 86400, 900
START = int(datetime(2026, 12, 30, tzinfo=UTC).timestamp())
END = START + 90 * DAY
FIRST = START - 7 * DAY
CASH, FEE, SLIP, STOP = 500.0, .008, .0005, .02
BUY = (1 + SLIP) * (1 + FEE)
SELL = (1 - SLIP) * (1 - FEE)
BUDGET = min(100., 2.50 / (1 - (1 - STOP) * SELL / BUY))
STATE = '<script id="bars" type="application/json">'


def utc(t):
    return datetime.fromtimestamp(t, UTC).strftime('%Y-%m-%d %H:%M')


def check(rows):
    if not rows:
        raise ValueError('No complete candles')
    for i, (t, o, h, l, c) in enumerate(rows):
        if type(t) is not int or t % STEP or (i and t != rows[i-1][0] + STEP):
            raise ValueError(f'Gap, duplicate or wrong interval around {t}')
        if not all(type(x) in (float, int) and math.isfinite(x) and x > 0 for x in (o,h,l,c)):
            raise ValueError('Invalid price')
        if not l <= min(o,c) <= max(o,c) <= h:
            raise ValueError('Invalid high/low')
    return rows


def parse(payload):
    if payload['error']:
        raise ValueError(payload['error'])
    raw = payload['result']['XXBTZEUR']
    # Kraken always includes an unfinished final candle.
    return check([[r[0], *map(float, r[1:5])] for r in raw[:-1]])


def fetch():
    with urllib.request.urlopen(URL, timeout=25) as response:
        return parse(json.load(response))


def merge(saved, new, cutoff):
    check(saved)
    check(new)
    data = {r[0]:r for r in saved}
    if saved[0][0] != FIRST or saved[-1][0] >= cutoff:
        raise ValueError('Unexpected archive period')
    for r in new:
        if FIRST <= r[0] < cutoff:
            if r[0] in data and data[r[0]] != r:
                raise ValueError('Revised candle at '+utc(r[0]))
            data[r[0]] = r
    rows = check([data[t] for t in sorted(data)])
    if rows[-1][0]+STEP != cutoff:
        raise ValueError('Missing last closed interval. Retry later.')
    return rows


def run(rows, initial=CASH):
    """Fixed size. Causal intraday replay. No trade can span a UTC day."""
    wallet = peak = initial
    drawdown = fees = friction = 0.
    trades, curve = [], []
    qty = hold = 0.
    pending = halt = used = False
    top = 0.
    for t, o, h, l, c in rows:
        slot = (t % DAY) // STEP
        if slot == 0:
            top, used, pending = 0., False, False
        if slot < 16:
            top = max(top, h)
        if not hold and slot == 17:
            hold = initial / (BUY * o)
        if pending and not halt:
            entry, entry_time = o, t
            stake = min(wallet, BUDGET)
            qty = stake / (entry * BUY)
            wallet -= stake
            pending, used = False, True
        if qty:
            trigger = entry * (1 - STOP)
            price = None
            if slot == 95:
                price, why = o, 'close'
            elif l <= trigger:
                price, why = min(o, trigger), 'stop'
            if price is not None:
                proceeds = price * qty * SELL
                gross = (price - entry) * qty
                pnl = proceeds - stake
                cost = gross - pnl
                fees += qty * FEE * (entry * (1 + SLIP) + price * (1 - SLIP))
                friction += cost
                wallet += proceeds
                trades.append(dict(entry_utc=utc(entry_time),exit_bar_utc=utc(t),
                                   entry_ref=entry,exit_ref=price,btc=qty,reason=why,
                                   gross=gross,cost=cost,net=pnl,balance=wallet))
                qty = 0.
                halt = wallet <= 450
        if 16 <= slot < 80 and not used and not halt and c > top:
            pending = True
        equity = wallet + qty * c * SELL
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
        curve.append([t + STEP, equity, hold * c * SELL if hold else initial])
    if qty or pending:
        raise ValueError('Replay must end flat')
    return dict(balance=wallet, fees=fees, cost=friction, gross=wallet-initial+friction,
                maxdd=drawdown, trades=trades, curve=curve, halted=halt,
                hold=curve[-1][2] if curve else initial)


def summary(rows):
    check(rows)
    if rows[0][0] != FIRST or rows[-1][0] + STEP < START or (rows[-1][0] + STEP) % DAY:
        raise ValueError('Expected seven control days and whole UTC days')
    control, experiment = rows[:672], rows[672:]
    view = run(experiment)
    back = run(control)
    days = len(experiment) // 96
    yesterday = view['curve'][-97][1] if days > 1 else CASH
    return back, view, dict(
        days=days, last_day_utc=utc(rows[-1][0])[:10] if days else None,
        balance=view['balance'], net=view['balance']-CASH,
        daily_net=view['balance']-yesterday, hold=view['hold'],
        vs_hold=view['balance']-view['hold'], cost=view['cost'], fees=view['fees'],
        gross=view['gross'], max_drawdown_pct=100*view['maxdd'], halted=view['halted'],
        trades=len(view['trades']), wins=sum(x['net']>0 for x in view['trades']),
        last_day_trades=[x for x in view['trades'] if x['entry_utc'][:10]==utc(rows[-1][0])[:10]])


def encoded(rows):
    return json.dumps(rows, separators=(',',':'))


def read_report(path):
    html = path.read_text(encoding='utf-8')
    data = html.split(STATE,1)[1].split('</script>',1)[0]
    digest = hashlib.sha256(data.encode()).hexdigest()
    if f'<!-- sha256 {digest} -->' not in html:
        raise ValueError('Report data checksum mismatch')
    return check(json.loads(data))


def write(rows, path=REPORT):
    back, view, info = summary(rows)
    data = encoded(rows)
    digest = hashlib.sha256(data.encode()).hexdigest()
    display = view if info['days'] else back
    chart = [[r[0],round(r[1],5),round(r[2],5)] for r in display['curve']]
    doc = (HERE / 'template.html').read_text(encoding='utf-8')
    payload = dict(info=info, curve=chart, trades=display['trades'], budget=BUDGET,
                   demo_net=back['balance']-CASH, demo_count=len(back['trades']),
                   demo_cost=back['cost'], demo_hold=back['hold'], demo_gross=back['gross'])
    doc = doc.replace('%%DATA%%',encoded(payload)).replace('%%BARS%%',data).replace('%%HASH%%',digest)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(doc, encoding='utf-8')
    if read_report(tmp) != rows:
        raise ValueError('Archive verification failed')
    tmp.replace(path)
    for name, result in [('trades',view),('control',back)]:
        with (path.parent / (name+'.csv')).open('w',newline='',encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames='entry_utc exit_bar_utc entry_ref exit_ref btc reason gross cost net balance'.split())
            writer.writeheader()
            for item in result['trades']:
                writer.writerow({k:round(v,10) if isinstance(v,float) else v for k,v in item.items()})
    return info


def update(path):
    rows = read_report(path)
    cutoff = min(END, int(time.time()) // DAY * DAY)
    if cutoff < rows[-1][0]+STEP:
        raise ValueError('Check system clock or archive date')
    if rows[-1][0]+STEP < cutoff:
        rows = merge(rows,fetch(),cutoff)
    return write(rows,path)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode',choices=['offline','update','watch'],nargs='?',default='offline')
    cli.add_argument('--report',type=Path,default=REPORT)
    args = cli.parse_args()
    while True:
        try:
            result = (write(read_report(args.report),args.report) if args.mode=='offline'
                      else update(args.report))
            print(json.dumps(result,indent=2),flush=True)
            if args.mode!='watch' or result['days'] >= 90:
                break
            time.sleep(max(30, DAY-int(time.time())%DAY+300))
        except (ValueError, KeyError, OSError, IndexError, TypeError) as err:
            if args.mode!='watch':
                raise
            print(f'Update failed: {err}. Retrying in 15 min.',flush=True)
            time.sleep(900)
