import csv
import tempfile
import unittest
from pathlib import Path

import paper
from bitvavo500 import engine
from .__main__ import HEADER, read_csv
from .compare import BARS, RULES, WINDOW, compare, entries


def flat(days=1, start=engine.HISTORY):
    return [[start + i * paper.STEP, 100, 100, 100, 100] for i in range(BARS * days)]


def rising(days):
    rows = flat(days)
    for i in range(0, len(rows), BARS):
        rows[i + 16][1:] = [100, 102, 100, 102]
        rows[i + 17][1:] = [103] * 4
        for row in rows[i + 18:i + BARS]:
            row[1:] = [110] * 4
    return rows


class ResearchTests(unittest.TestCase):
    def test_baseline_parity(self):
        rows, _ = engine.history()
        reference = engine.simulate(rows)
        report = compare(rows, engine.FEE)
        self.assertEqual(report['last_day'], '2026-12-22')
        full = report['full']
        self.assertEqual(full['days'], 60)
        self.assertAlmostEqual(full['hold_full'], reference['hold'])
        result = full['results']['breakout']
        self.assertEqual(len(result['trades']), 35)
        for key in ('balance', 'gross', 'net', 'cost', 'maxdd'):
            self.assertAlmostEqual(result[key], reference[key])
        for a, b in zip(result['trades'], reference['trades'], strict=True):
            for key in ('entry_utc', 'exit_bar_utc', 'entry_ref', 'exit_ref', 'reason'):
                self.assertEqual(a[key], b[key])
        self.assertEqual(compare(rows, engine.FEE), report)

    def test_entry_next_open_and_stop_on_entry(self):
        rows = rising(1)
        rows[17][3] = 90
        t = compare(rows, 0)['full']['results']['momentum']['trades'][0]
        self.assertEqual(t['entry_ref'], 103)
        self.assertEqual(t['exit_bar_utc'], t['entry_utc'])
        self.assertEqual(t['reason'], 'stop')
        self.assertAlmostEqual(t['exit_ref'], 103 * 0.98)

    def test_gap_and_halt(self):
        rows = rising(3)
        rows[18][1:] = [1] * 4
        result = compare(rows, engine.FEE)['full']['results']['breakout']
        self.assertEqual(result['trades'][0]['exit_ref'], 1)
        self.assertTrue(result['halted'])
        self.assertEqual(len(result['trades']), 1)

    def test_rebound_and_cross(self):
        rows = flat()
        rows[15][1:] = [98] * 4
        rows[16][1:] = [99] * 4
        rows[17][1:] = [100.5] * 4
        self.assertEqual(entries(rows)['reversion'], 17)
        self.assertEqual(entries(rows)['pullback'], 18)

    def test_signal_window(self):
        rows = flat()
        rows[80][1:] = [120] * 4
        self.assertFalse(entries(rows))
        rows[79][1:] = [120] * 4
        self.assertEqual(entries(rows)['breakout'], 80)

    def test_walk_forward_cash_and_no_future_selection(self):
        rows = flat(WINDOW) + rising(WINDOW + 1)[WINDOW * BARS:]
        report = compare(rows, engine.FEE)['walk_forward']
        self.assertEqual(report['folds'][0]['rule'], 'cash')
        self.assertEqual(report['results']['selector']['balance'], 500)
        rows = rising(2 * WINDOW + 1)
        view = compare(rows, engine.FEE)['walk_forward']
        self.assertEqual([f['days'] for f in view['folds']], [WINDOW, 1])
        self.assertEqual(view['folds'][0]['rule'], RULES[0])
        self.assertEqual(len(view['results']['selector']['trades']), WINDOW + 1)
        rows[WINDOW * BARS + 17][3] = 50
        changed = compare(rows, engine.FEE)['walk_forward']
        self.assertEqual(changed['folds'][0], view['folds'][0])
        self.assertLess(changed['results']['selector']['net'], view['results']['selector']['net'])

    def test_boundaries(self):
        rows = flat()
        for bad in (rows[1:], rows[:-1], rows + rows, flat(start=paper.FIRST),
                    flat(start=paper.START), flat(start=engine.HISTORY + 1)):
            with self.assertRaises(ValueError):
                compare(bad, engine.FEE)
        for fee in (float('nan'), -0.01, 1):
            with self.assertRaises(ValueError):
                compare(rows, fee)
        self.assertNotIn('walk_forward', compare(rows, 0))

    def test_csv_single_source(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'data.csv'
            rows = flat()
            for column, value in [(None, None), (0, 'B'), (1, 'BTC/USD'), (7, 'nan'), (7, -1)]:
                data = [['A', 'BTC/EUR', *row, 0] for row in rows]
                if column is not None:
                    data[-1][column] = value
                with path.open('w', newline='', encoding='utf-8') as file:
                    csv.writer(file).writerows([HEADER, *data])
                if column is None:
                    self.assertEqual(read_csv(path), ('A', rows))
                else:
                    with self.assertRaises(ValueError):
                        read_csv(path)
