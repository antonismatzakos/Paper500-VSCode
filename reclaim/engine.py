"""One failed breakdown setup. Same rules for an incomplete and a finished day."""
from collections import Counter

from intraday import engine as risk
from intraday.market import candles
from paper import CASH, DAY, utc

LOOKBACK = 240 * 60
BAR = 120
UNTIL = 20 * 3600


def normalize(raw, start, end):
    rows = {}
    if not isinstance(raw, list) or not raw:
        raise ValueError('Missing Bitvavo data')
    for item in raw:
        ts = item[0]
        if type(ts) is not int or ts % 60000 or not start*1000 <= ts < end*1000:
            raise ValueError('Bad minute boundary')
        t = ts // 1000
        if t in rows:
            raise ValueError('Duplicate minute')
        rows[t] = candles([item], 60, t+60, 1)[0]
    return rows


def signal(rows, t):
    """The two minute candle ending at t is separate from the prior four hours."""
    start = t-BAR
    try:
        first, last = rows[start], rows[t-60]
        prior = [rows[k] for k in range(start-LOOKBACK, start, 60)]
    except KeyError:
        return 'gap', None
    price = last[4]
    low = min(first[3], last[3])
    support = min(r[3] for r in prior)
    if not (low < support < price and price > first[1]):
        return 'no_reclaim', None
    stop = min(.999*low, .994*price)
    target = max(r[2] for r in prior)
    if target <= price:
        return 'room', None
    plan = risk.plan(price, stop, target, CASH)
    if plan['rr'] < risk.MIN_RR:
        return 'room', None
    return 'candidate', dict(signal_at=t, support=support, low=low, reference=price,
                             action='BUY', due=t+60, plan=plan, target=target, stop=stop)


def session(rows, day, end, verify=None):
    if day % DAY or not day < end <= day+DAY or end % BAR:
        raise ValueError('Expected one UTC session')
    counts = Counter()
    state = risk.initial()
    def result(status, order=None):
        trade = state['trades'][0] if state['trades'] else None
        return dict(date=utc(day)[:10], status=status, counts=dict(counts), order=order,
                    trade=trade, position=state['position'], missing=(end-day)//60-len(rows))

    for t in range(day+LOOKBACK+BAR, min(day+UNTIL, end)+1, BAR):
        code, order = signal(rows, t)
        counts[code] += 1
        if not order:
            continue
        if t == end:
            return result('pending', order)
        # One full minute to observe the close. Cancel if the setup has already ended.
        if t not in rows or t+60 not in rows:
            return result('unresolved', order)
        if rows[t][3] <= order['stop'] or rows[t][2] >= order['target']:
            counts['expired'] += 1
            continue
        state['pending'] = order
        for k in range(t+60, min(end, day+risk.FLAT+60), 60):
            if k not in rows:
                # A complete, independently observed range can rule out both exits.
                # Never infer an entry, closing auction, price or stop fill from it.
                base = k//300*300
                pos = state['position']
                if not pos or not verify or base+300 > end or k >= day+risk.FLAT:
                    return result('unresolved', order)
                check = verify(base)
                if not check or not pos['stop'] < check[3] <= check[2] < pos['target']:
                    return result('unresolved', order)
                counts['verified_minutes'] += 1
                pos['next'] = k+60
                continue
            risk.advance(state, [rows[k]], k+60)
            if state['trades']:
                return result('closed', order)
            if not state['position']:
                counts['cancelled'] += 1
                break
        if state['position']:
            return result('open', order)
    return result('flat')


def summarize(days, first, last):
    if not days or any(d['status'] in ('open', 'pending') for d in days):
        raise ValueError('Expected completed sessions')
    fills = [d['trade'] for d in days if d['trade']]
    counts = sum((Counter(d['counts']) for d in days), Counter())
    balance = peak = CASH
    dd = 0.
    line = [balance]
    for item in days:
        if item['trade']:
            balance += item['trade']['net']
        peak = max(peak, balance)
        dd = max(dd, 1-balance/peak)
        line.append(balance)
    ratio = last*risk.SELL/(first*risk.BUY) if first and last else None
    return dict(start=days[0]['date'], end=days[-1]['date'], days=len(days),
                unresolved=sum(d['status']=='unresolved' for d in days),
                missing=sum(d['missing'] for d in days), counts=dict(counts), trades=len(fills),
                wins=sum(t['net'] > 0 for t in fills), balance=balance, net=balance-CASH,
                gross=sum(t['net']+t['cost'] for t in fills), cost=sum(t['cost'] for t in fills),
                drawdown=dd, curve=line, hold=CASH*ratio if ratio else None,
                hold100=CASH+100*(ratio-1) if ratio else None)
