"""Generate the three independent Bitvavo reports in one local dashboard."""

import argparse
import csv
import json
import time

from . import engine as b
from .report import dashboard


def build(folder, update=False):
    history, control = b.history()
    folder.mkdir(parents=True, exist_ok=True)
    state = folder / 'forward.json'
    saved = b.load(state, b.START) if state.exists() else []
    end = b.cutoff(time.time())
    if saved and (saved[-1][0] + b.STEP > end or len(saved) % 96):
        raise ValueError('Unexpected forward state')
    forward = b.extend(saved, end) if update else saved
    results = {
        label: b.simulate(rows)
        for label, rows in [
            ('history', history),
            ('control', control),
            ('forward', forward),
        ]
    }
    doc = dashboard(results)
    fields = [
        'entry_utc',
        'exit_bar_utc',
        'entry_ref',
        'exit_ref',
        'btc',
        'reason',
        'gross',
        'cost',
        'net',
        'balance',
    ]
    output = {}
    for key, result in results.items():
        with (folder / (key + '.csv')).open('w', newline='', encoding='utf-8') as file:
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            writer.writerows(result['trades'])
        output[key] = {k: v for k, v in result.items() if k not in ('trades', 'curve')}
        output[key].update(
            trades=len(result['trades']),
            wins=sum(t['net'] > 0 for t in result['trades']),
            last_day_utc=result['curve'][-1][0] if result['curve'] else None,
        )
    if forward != saved:
        b.save(state, forward)
    (folder / 'summary.json').write_text(json.dumps(output, indent=2), encoding='utf-8')
    path = folder / 'Bitvavo500.html'
    temp = path.with_suffix('.tmp')
    temp.write_text(doc, encoding='utf-8')
    temp.replace(path)
    return output


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        '--update',
        action='store_true',
        help='Add complete UTC days from the public Bitvavo API',
    )
    summary = build(b.LOCAL, cli.parse_args().update)
    for name, r in summary.items():
        print(
            f'{name:8} {r["days"]:2} days | {r["trades"]:2} trades | EUR {r["balance"]:.2f} | net {r["net"]:+.2f}'
        )
    print(b.LOCAL / 'Bitvavo500.html')
