"""Public market scans, isolated SQLite paper ledger and opt-in local GPT decisions."""
import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from bitvavo500.engine import FEE
from paper import HERE, SLIP, utc
from . import engine as e, market

LOCAL = HERE / 'local' / 'intraday' / 'balanced-plus'
RULES = dict(profile=e.PROFILE, full_rr=e.FULL_RR, stake=e.MAX_STAKE, risk=e.RISK, loss=e.DAILY_LOSS, count=e.MAX_TRADES,
             min_rr=e.MIN_RR, fee=FEE, slip=SLIP, flat='23:45 UTC')
PROMPT = """Paper simulation only. Use only supplied numbers. Do not call tools or access files.
You are the discretionary GPT day trader for BTC/EUR spot. No leverage. Decide now.
Read closed 4h/1h regime, 15m structure, 5m setup, 2m trigger and 1m timing.
Each frame key is minutes. Last bars are [UTC seconds,open,high,low,close,BTC].
Compare volume, VWAP, ATR, candles, RSI, EMA and MACD. Check current spread, top ten
book share and taker buy share. Book depth can vanish. Use the recent thesis and fills.
Balanced+ profile. Evaluate breakout, pullback, failed breakdown and VWAP reclaim.
Use 2m for timing and 15m/1h for room to run. The reference plan is a candidate only.
A clear trigger plus one independent confirmation (e.g. volume or buy flow) can be
enough for early entry. Do not require all periods to agree or always wait for a retest.
If the prior trigger is met, decide on it now and explain any veto. Do not keep
moving it away. Never increase a target or tighten a stop just to pass the filter.
With no position choose WAIT or BUY. With a position choose HOLD or SELL. Never add.
For BUY give structural stop and achievable target in EUR using levels and volatility.
Entry is next minute open after decision. Allow for fees and slippage on both sides.
Require net reward/risk >=1.15. From 1.15 to below 1.50 use half caps. Never force
activity. Respect daily limits. Exit on thesis failure or when time runs out.
For other actions stop and target must be zero. In Greek explain specific evidence,
the trigger for the next action and what invalidates the idea. No profit promises."""
FIELDS = ('action', 'reason', 'trigger', 'invalidation', 'stop', 'target')
SCHEMA = dict(type='object', additionalProperties=False, required=list(FIELDS),
              properties={k: {'type': 'number' if k in ('stop', 'target') else 'string'}
                          for k in FIELDS})
SCHEMA['properties']['action']['enum'] = ['BUY', 'WAIT', 'HOLD', 'SELL']


def encode(x):
    return json.dumps(x, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def connect():
    LOCAL.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(LOCAL / 'journal.sqlite')
    db.execute('CREATE TABLE IF NOT EXISTS scans (t INTEGER PRIMARY KEY, snapshot TEXT, '
               'state TEXT, decision TEXT)')
    return db


def latest(db):
    row = db.execute('SELECT snapshot,state,decision FROM scans ORDER BY t DESC LIMIT 1').fetchone()
    if row:
        return json.loads(row[0]), json.loads(row[1]), json.loads(row[2] or 'null')
    return None, e.initial(), None


def export(db):
    snap, state, decision = latest(db)
    if snap is None:
        raise ValueError('Scan first')
    history = [json.loads(d) for d, in db.execute(
        'SELECT decision FROM scans WHERE decision IS NOT NULL ORDER BY t DESC LIMIT 100')]
    report = dict(market='Bitvavo BTC-EUR', rules=RULES, snapshot=snap, state=state,
                  equity=e.equity(state, snap['micro']['bid']), history=history, decision=decision)
    if all(k in snap['frames'] for k in ('2', '15', '60')):
        report['reference'] = e.reference(snap['frames'], snap['micro']['ask'])
    dest = LOCAL / 'session.json'
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=LOCAL, delete=False) as f:
        f.write(encode(report))
    Path(f.name).replace(dest)
    return report


def scan(db):
    snap, bars = market.snapshot()
    end = snap['cutoff']
    with db:
        db.execute('BEGIN IMMEDIATE')
        prev, state, _ = latest(db)
        if prev and prev['cutoff'] >= end:
            raise ValueError('Already scanned this interval')
        if state['position'] or state['pending']:
            cursor = (state['position']['next'] if state['position'] else state['pending']['due'])
            if cursor < bars[0][0]:
                stop = min(bars[0][0], cursor//86400*86400+e.FLAT+60)
                bars = market.fetch_bars(1, stop, (stop-cursor)//60) + bars
        e.advance(state, bars, end)
        db.execute('INSERT INTO scans VALUES(?,?,?,NULL)', (end, encode(snap), encode(state)))
    return export(db)


def record(db, fingerprint, answer, source):
    with db:
        db.execute('BEGIN IMMEDIATE')
        snap, state, prev = latest(db)
        if not snap or prev or snap['digest'] != fingerprint:
            raise ValueError('Missing, changed or already decided snapshot')
        if set(answer) != set(FIELDS):
            raise ValueError('Invalid decision fields')
        if answer['action'] != 'BUY' and (answer['stop'] != 0 or answer['target'] != 0):
            raise ValueError('Unexpected new levels')
        item = e.decide(state, snap, answer, time.time())
        item.update(source=source, cutoff=snap['cutoff'], digest=fingerprint,
                    reference=snap['frames']['2']['close'])
        db.execute('UPDATE scans SET decision=?,state=? WHERE t=?',
                   (encode(item), encode(state), item['cutoff']))
    return export(db)


def brief(report):
    s, state = report['snapshot'], report['state']
    frames = {n: dict(f, bars=f['bars'][-6:]) for n, f in s['frames'].items()}
    return dict(cutoff_utc=utc(s['cutoff']), observed=s['observed'], micro=s['micro'],
                frames=frames, reference=report.get('reference'), position=state['position'], pending=state['pending'],
                equity=report['equity'], rules=RULES, limits_risk_count=e.limits(state, s['cutoff']),
                recent=report['history'][:2], trades=state['trades'][-3:])


def codex(report):
    """Only for explicit local use with a signed-in ChatGPT CLI. No fallback to API billing."""
    cli = shutil.which('codex')
    if not cli:
        raise ValueError('Missing Codex CLI')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('OPENAI_', 'CODEX_API_'))}
    with tempfile.TemporaryDirectory() as work:
        options = dict(cwd=work, env=env, encoding='utf-8', capture_output=True, check=True)
        status = subprocess.run([cli, 'login', 'status'], timeout=8, **options)
        if 'logged in using chatgpt' not in (status.stdout + status.stderr).lower():
            raise ValueError('ChatGPT sign-in required for optional Codex mode')
        schema = Path(work) / 'decision.json'
        schema.write_text(encode(SCHEMA), encoding='utf-8')
        args = [cli, 'exec', '--ignore-user-config', '--ephemeral', '--skip-git-repo-check',
                '--sandbox', 'read-only', '--output-schema', str(schema), '-']
        result = subprocess.run(args, input=PROMPT+'\n'+encode(brief(report)), timeout=70, **options)
        return json.loads(result.stdout)


def run(db, count, use_codex):
    for i in range(count):
        if i:
            time.sleep(max(0, (int(time.time())//120+1)*120+3-time.time()))
        try:
            report = scan(db)
            print(encode(brief(report)), flush=True)
            print('Digest', report['snapshot']['digest'], flush=True)
            if use_codex and not report['state']['pending']:
                answer = codex(report)
                result = record(db, report['snapshot']['digest'], answer, 'Codex CLI')
                print(encode(result['decision']), flush=True)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
            print('Skipped, no new order:', str(exc), file=sys.stderr, flush=True)
            if count == 1:
                raise SystemExit(1) from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    scanner = commands.add_parser('scan')
    scanner.add_argument('--cycles', type=int, default=1)
    scanner.add_argument('--codex', action='store_true', help='Uses your local Codex allowance')
    commands.add_parser('export')
    commands.add_parser('record').add_argument('digest')
    args = parser.parse_args()
    db = connect()
    try:
        if args.command == 'record':
            answer = json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
            print(encode(record(db, args.digest, answer, 'Chat input')['decision']))
        elif args.command == 'scan':
            if not 1 <= args.cycles <= 720:
                parser.error('Use 1 through 720 cycles')
            run(db, args.cycles, args.codex)
        else:
            export(db)
        print(LOCAL / 'session.json')
    finally:
        db.close()


if __name__ == '__main__':
    main()
