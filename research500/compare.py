"""Fixed intraday signals. Entries always use the NEXT candle's open."""

import math

import paper
from paper import BUDGET, CASH, DAY, FIRST, SLIP, STEP, STOP, utc

RULES = ('breakout', 'momentum', 'reversion', 'pullback')
BARS = DAY // STEP
WINDOW = 20


def entries(day):
    """First qualifying signal per rule. Only closed candles through i are visible."""
    top = max(row[2] for row in day[:16])
    closes = [row[4] for row in day[:16]]
    found = {}
    for i in range(16, 80):
        c = day[i][4]
        mean = sum(closes[-16:]) / 16
        if c > top:
            found.setdefault('breakout', i + 1)
        if c >= closes[i - 4] * 1.01:
            found.setdefault('momentum', i + 1)
        if closes[i - 1] <= mean * 0.99 and c > closes[i - 1]:
            found.setdefault('reversion', i + 1)
        if c > mean >= closes[i - 1] and c > closes[i - 16]:
            found.setdefault('pullback', i + 1)
        closes.append(c)
    return found


def trade(day, index, buy, sell):
    start, price = day[index][:2]
    qty = BUDGET / (price * buy)
    stop = price * (1 - STOP)
    marks = []
    for t, op, _, low, close in day[index:]:
        if t % DAY == DAY - STEP:
            exit_price, reason = op, 'close'
        elif low <= stop:
            exit_price, reason = min(op, stop), 'stop'
        else:
            marks.append(qty * close * sell - BUDGET)
            continue
        gross = qty * (exit_price - price)
        net = qty * exit_price * sell - BUDGET
        marks.append(net)
        return dict(entry_utc=utc(start), exit_bar_utc=utc(t), reason=reason,
                    entry_ref=price, exit_ref=exit_price, gross=gross,
                    net=net, cost=gross - net, marks=marks)
    raise ValueError('Missing end of day')


def replay(days, choices):
    balance = peak = CASH
    maxdd = 0.0
    trades = []
    for signals, rule in zip(days, choices, strict=True):
        if balance <= 450:
            break
        if rule not in signals:
            continue
        fill = signals[rule]
        for mark in fill['marks']:
            equity = balance + mark
            peak = max(peak, equity)
            maxdd = max(maxdd, 1 - equity / peak)
        balance += fill['net']
        trades.append(dict(rule=rule, balance=balance,
                           **{k: v for k, v in fill.items() if k != 'marks'}))
    return dict(balance=balance, net=balance - CASH, maxdd=maxdd, halted=balance <= 450,
                gross=sum(t['gross'] for t in trades), cost=sum(t['cost'] for t in trades),
                wins=sum(t['net'] > 0 for t in trades), trades=trades)


def select(past):
    """Cash wins ties at zero. Positive ties use the fixed order in RULES."""
    scores = {'cash': 0.0}
    for rule in RULES:
        scores[rule] = replay(past, [rule] * len(past))['net']
    return max(scores, key=scores.get), scores


def compare(rows, fee):
    paper.check(rows)
    if rows[0][0] < 0 or rows[0][0] % DAY or len(rows) % BARS or rows[-1][0] >= FIRST:
        raise ValueError('Use complete historical UTC days before 2026-12-23')
    if not math.isfinite(fee) or not 0 <= fee < 1:
        raise ValueError('Invalid fee')
    buy, sell = (1 + SLIP) * (1 + fee), (1 - SLIP) * (1 - fee)
    days = []
    for i in range(0, len(rows), BARS):
        day = rows[i:i + BARS]
        days.append({r: trade(day, j, buy, sell) for r, j in entries(day).items()})

    def evaluate(start):
        sample = days[start:]
        ratio = rows[-1][4] * sell / (rows[start * BARS + 17][1] * buy)
        return dict(first_day=utc(rows[start * BARS][0])[:10], days=len(sample),
                    cash=CASH, hold_stake=CASH + BUDGET * (ratio - 1), hold_full=CASH * ratio,
                    results={r: replay(sample, [r] * len(sample)) for r in RULES})

    report = dict(last_day=utc(rows[-1][0])[:10], fee=fee, slippage=SLIP,
                  stake=BUDGET, stop=STOP, full=evaluate(0))
    if len(days) > WINDOW:
        choices, folds = [], []
        for i in range(WINDOW, len(days), WINDOW):
            rule, scores = select(days[i - WINDOW:i])
            count = min(WINDOW, len(days) - i)
            folds.append(dict(first_day=utc(rows[i * BARS][0])[:10], days=count,
                              rule=rule, prior_net=scores))
            choices.extend([rule] * count)
        test = evaluate(WINDOW)
        test['results']['selector'] = replay(days[WINDOW:], choices)
        test.update(folds=folds, training_days=WINDOW)
        report['walk_forward'] = test
    return report
