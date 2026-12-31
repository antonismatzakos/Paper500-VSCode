"""One long at a time. Decisions are recorded before their first eligible minute."""
import math

from gpt500.engine import BUY, SELL
from paper import CASH, DAY, utc

RISK, MAX_STAKE, DAILY_LOSS, MAX_TRADES = 2.50, 100., 5., 5
PROFILE = 'Balanced+'
MIN_RR, FULL_RR = 1.15, 1.50
FLAT = DAY-900


def initial():
    return dict(balance=CASH, position=None, pending=None, trades=[], events=[])


def plan(entry, stop, target, cash, risk=RISK):
    if not all(type(x) in (float, int) and math.isfinite(x) for x in (entry, stop, target)):
        raise ValueError('Bad price')
    if not 0 < stop < entry < target:
        raise ValueError('Expected positive stop < entry < target')
    loss = 1-stop*SELL/(entry*BUY)
    gain = target*SELL/(entry*BUY)-1
    # Smaller exposure for early entries, also when a gap worsens the ratio.
    reduced = gain/loss < FULL_RR
    scale = .5 if reduced else 1.
    stake = min(cash, MAX_STAKE*scale, min(risk, RISK*scale)/loss)
    return dict(entry=entry, stop=stop, target=target, stake=stake, reduced=reduced,
                loss=stake*loss, gain=stake*gain, rr=gain/loss, breakeven=entry*BUY/SELL)


def reference(frames, ask):
    """Illustrative long idea for GPT to assess. No order placement or automatic BUY."""
    fast = frames['2']
    bars = fast['bars']
    last, prev = bars[-1], bars[-2]
    base = min(r[3] for r in bars[-5:])
    stop = min(base - .25 * fast['atr14'], ask - fast['atr14'])
    cap = ask + 2 * frames['60']['atr14']
    levels = sorted({min(cap, frames[k]['resistance']) for k in ('15', '60')
                     if frames[k]['resistance'] > ask})
    target = next((p for p in levels if p >= ask*(1+MIN_RR)*BUY/SELL - MIN_RR*stop),
                  max(levels, default=0))
    rising = last[4] > max(last[1], prev[4])
    if rising and last[4] > max(r[2] for r in bars[-6:-1]):
        setup = 'breakout'
    elif rising and last[3] < min(r[3] for r in bars[-6:-1]) < last[4]:
        setup = 'reversal'
    elif rising and prev[4] <= fast['vwap20'] < last[4]:
        setup = 'reclaim'
    elif rising and frames['60']['trend'] == 'up' and last[3] <= fast['ema9'] <= last[4]:
        setup = 'pullback'
    else:
        setup = None
    if not 0 < stop < ask < target:
        return dict(setup=setup, plan=None, eligible=False)
    p = plan(ask, stop, target, CASH)
    return dict(setup=setup, plan=p, eligible=bool(setup and p['rr'] >= MIN_RR))


def limits(state, t):
    today = [r for r in state['trades'] if r['exit_at']//DAY == t//DAY]
    remaining = DAILY_LOSS + sum(min(0, r['net']) for r in today)
    return min(RISK, max(0., remaining)), len(today)


def guard(state, t, price, stop, target):
    risk, count = limits(state, t)
    if t % DAY >= FLAT or count >= MAX_TRADES or risk < .01:
        raise ValueError('Daily limit or end of session')
    p = plan(price, stop, target, state['balance'], risk)
    if p['rr'] < MIN_RR:
        raise ValueError('Insufficient net reward/risk')
    return p


def decide(state, snap, answer, now):
    if not snap['observed'] <= now < snap['cutoff']+120 or now-snap['observed'] > 90:
        raise ValueError('Expired snapshot')
    if state['pending']:
        raise ValueError('Execution pending')
    action = answer['action']
    if action not in (('SELL', 'HOLD') if state['position'] else ('BUY', 'WAIT')):
        raise ValueError('Impossible action')
    for key in ('reason', 'trigger', 'invalidation'):
        if not isinstance(answer[key], str) or not answer[key].strip() or len(answer[key]) > 600:
            raise ValueError('Missing or long explanation')
    due = (int(now)//60+1)*60
    record = dict(answer, at=now)
    if action == 'BUY':
        if due//DAY != int(now)//DAY:
            raise ValueError('Overnight order')
        record['plan'] = guard(state, due, snap['micro']['ask'], answer['stop'], answer['target'])
    if action in ('BUY', 'SELL'):
        record['due'] = due
        state['pending'] = record
    return record


def close(state, t, price, why):
    p = state['position']
    qty = p['stake']/(p['entry']*BUY)
    net = qty*price*SELL-p['stake']
    cost = qty*(price-p['entry'])-net
    state['balance'] += net
    state['trades'].append(dict(p, exit_at=t, exit_price=price, reason=why, net=net, cost=cost))
    state['position'] = None


def advance(state, rows, end):
    """Use only full minutes. Never skip a bar while carrying risk."""
    order, pos = state['pending'], state['position']
    if not (order or pos):
        return
    cursor = pos['next'] if pos else order['due']
    bars = {r[0]: r for r in rows}
    if len(bars) != len(rows):
        raise ValueError('Duplicate settlement bar')
    for t in range(cursor, end, 60):
        if t not in bars:
            raise ValueError('Missing settlement bar '+utc(t))
        _, op, high, low, _, _ = bars[t]
        sell = False
        if order and t == order['due']:
            state['pending'] = None
            if order['action'] == 'BUY':
                try:
                    pos = guard(state, t, op, order['stop'], order['target'])
                except ValueError as exc:
                    state['events'].append(dict(at=t, reason=str(exc)))
                    return
                # Never enlarge a confirmed order if the next open improves its ratio.
                if 'plan' in order and pos['stake'] > order['plan']['stake']:
                    factor = order['plan']['stake']/pos['stake']
                    pos['stake'] = order['plan']['stake']
                    pos['loss'] *= factor
                    pos['gain'] *= factor
                    pos['reduced'] = order['plan']['reduced'] or pos['reduced']
                pos.update(entry_at=t, next=t)
                state['position'] = pos
            else:
                sell = True
        stop, target = pos['stop'], pos['target']
        if op <= stop:
            close(state, t, op, 'gap')
        elif op >= target:
            close(state, t, target, 'target')
        elif sell or t % DAY >= FLAT:
            close(state, t, op, 'GPT' if sell else 'session')
        elif low <= stop:
            close(state, t, stop, 'stop')
        elif high >= target:
            close(state, t, target, 'target')
        else:
            pos['next'] = t+60
            continue
        state['pending'] = None
        return


def equity(state, bid):
    p = state['position']
    return state['balance'] + (p['stake']*(bid*SELL/(p['entry']*BUY)-1) if p else 0)
