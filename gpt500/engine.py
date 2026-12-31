"""Execute a recorded paper journal. No calls to a model or private endpoint."""

import json
from pathlib import Path

import paper
from bitvavo500 import engine as venue
from paper import CASH, BUDGET, SLIP, STEP, DAY, STOP, utc
from research500 import compare as lab
from research500 import validation as v

HERE = Path(__file__).parent
LOCAL = paper.HERE / 'local' / 'gpt500'
END = v.START
START = END - 3 * DAY
TRAIN = START - 360 * DAY
CHECKPOINTS = (8, 12, 16, 20)
BUY = (1 + venue.FEE) * (1 + SLIP)
SELL = (1 - venue.FEE) * (1 - SLIP)
TRAIN_DIGEST = '83373ef0469393c2d72e81444cbc1405abcccfad8f395dac1af5addce963311d'
PILOT_DIGEST = 'c648fdb558bebbd2de217ad1fb4b4ac47258f13903e10ebeb0f49adc5652e803'


def snapshot(rows, as_of):
    """Exactly 24h leading up to but excluding the decision timestamp."""
    view = [r for r in rows if as_of - DAY <= r[0] < as_of]
    if len(view) != lab.BARS or view[-1][0] + STEP != as_of:
        raise ValueError('Missing closed data at ' + utc(as_of))
    paper.check([r[:5] for r in view])
    return view


def verify(rows, choices, first, end):
    times = [d + h * 3600 for d in range(first, end, DAY) for h in CHECKPOINTS]
    if [c['as_of'] for c in choices] != times:
        raise ValueError('Missing, duplicate or unplanned decision')
    for t, item in zip(times, choices, strict=True):
        if item['stamp'] != utc(t) or item['digest'] != venue.digest(snapshot(rows, t)):
            raise ValueError('Input mismatch at ' + utc(t))
        if not item['reason'].strip():
            raise ValueError('Missing explanation')


def execute(day, orders):
    """A sell at the open precedes intrabar movement. A gap through a stop fills at open."""
    if len(day) != lab.BARS or day[0][0] % DAY:
        raise ValueError('Expected a complete UTC day')
    paper.check(day)
    entry = result = None
    marks = []
    for t, op, _, low, close in day:
        action = orders.get(t)
        if action is not None:
            allowed = {'HOLD', 'SELL'} if entry else {'WAIT'} if result else {'WAIT', 'BUY'}
            if action not in allowed:
                raise ValueError('Impossible action at ' + utc(t))
            if action == 'BUY':
                entry, price = t, op
                qty = BUDGET / (price * BUY)
                stop = price * (1 - STOP)
        if entry is None:
            continue
        if op <= stop:
            exit_price, reason = op, 'stop'
        elif action == 'SELL':
            exit_price, reason = op, 'gpt'
        elif t % DAY == DAY - STEP:
            exit_price, reason = op, 'close'
        elif low <= stop:
            exit_price, reason = stop, 'stop'
        else:
            marks.append(close * qty * SELL - BUDGET)
            continue
        net = exit_price * qty * SELL - BUDGET
        gross = (exit_price - price) * qty
        result = dict(entry_utc=utc(entry), exit_bar_utc=utc(t), reason=reason,
                      entry_ref=price, exit_ref=exit_price, gross=gross,
                      net=net, cost=gross - net, marks=marks + [net])
        entry = None
    return {'gpt': result} if result else {}


def run(training, pilot, choices):
    if venue.digest(training) != TRAIN_DIGEST or venue.digest(pilot) != PILOT_DIGEST:
        raise ValueError('Unexpected public dataset. Do not mix or revise the pilot.')
    rows = training[-lab.BARS:] + pilot
    verify(rows, choices, START, END)
    full = [d for d in v.daily(training, TRAIN, START) if d]
    days = v.daily(pilot, START, END)
    past = [v.signals(day, SLIP) for day in full]
    current = [v.signals(day, SLIP) for day in days]
    observations = v.learn(full + days, past + current)
    orders = {c['as_of']: c['decision'] for c in choices}
    for day, sample in zip(days, current, strict=True):
        sample.update(execute(day, orders))
        index = lab.entries(day).get('breakout')
        if index is not None:
            sample['breakout'] = lab.trade(day, index, BUY, SELL)
    results = {k: lab.replay(current, [k] * len(days))
               for k in ('gpt', 'breakout', 'reversion', 'knn', 'cash')}
    ratio = pilot[-1][1] * SELL / (pilot[32][1] * BUY)
    return dict(first=utc(START), end=utc(END), venue=venue.VENUE, initial=CASH,
                fee=venue.FEE, slippage=SLIP, stake=BUDGET, stop=STOP,
                training_days=len(full), training_signals=sum(t['entry'] < utc(START)
                                                             for t in observations),
                hold_stake=CASH + BUDGET * (ratio - 1), hold_full=CASH * ratio,
                decisions=[dict(c, last_close=snapshot(rows, c['as_of'])[-1][4],
                                next_open=rows[(c['as_of'] - START) // STEP + lab.BARS][1])
                           for c in choices], results=results)


def build(download=False):
    folder = LOCAL / 'train'
    folder.mkdir(parents=True, exist_ok=True)
    training = []
    for t in range(TRAIN, START, v.PAGE):
        training.extend(v.cached_page(folder / f'{t}.json', t, download))
    path = LOCAL / 'pilot.json'
    if path.exists():
        pilot = json.loads(path.read_text(encoding='utf-8'))
    elif download:
        pilot = [r for r in v.normalize_page(v.fetch(START), START) if r[0] < END]
        if venue.digest(pilot) != PILOT_DIGEST:
            raise ValueError('Unexpected pilot data')
        with path.open('x', encoding='utf-8') as file:
            json.dump(pilot, file)
    else:
        raise ValueError('Run python -m gpt500 --download first')
    choices = json.loads((HERE / 'decisions.json').read_text(encoding='utf-8'))
    return run(training, pilot, choices)
