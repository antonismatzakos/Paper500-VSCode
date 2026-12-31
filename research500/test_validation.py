import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bitvavo500 import engine
from . import validation as v
from .test_compare import flat


def rebound(price):
    day = flat()
    day[15][1:] = [97] * 4
    day[16][1:] = [price] * 4
    return day


class FilterTests(unittest.TestCase):
    def test_fee_gate_and_first_signal_only(self):
        day = rebound(99)
        day[20][1:] = [96] * 4
        day[21][1:] = [97] * 4
        self.assertEqual(list(v.signals(day, v.SLIP)), ['reversion'])
        result = v.signals(rebound(98), v.SLIP)
        self.assertEqual(result['reversion'], result['filtered'])
        self.assertAlmostEqual(v.THRESHOLD, 0.0120361, places=6)

    def test_no_future_information(self):
        day = rebound(98)
        before = v.signals(day, v.SLIP)
        day[17][1:] = [105, 105, 90, 103]
        after = v.signals(day, v.SLIP)
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual(after['filtered']['entry_ref'], 105)
        self.assertEqual(after['filtered']['reason'], 'stop')

    def test_stress_keeps_entries_and_increases_cost(self):
        day = rebound(98.5)
        normal = v.signals(day, v.SLIP)['filtered']
        stress = v.signals(day, 2 * v.SLIP)['filtered']
        self.assertEqual(normal['entry_utc'], stress['entry_utc'])
        self.assertGreater(stress['cost'], normal['cost'])
        self.assertLess(stress['net'], normal['net'])

    def test_incomplete_days_keep_their_slot(self):
        rows = [r + [0] for r in flat(3, v.START)]
        del rows[100]
        days = v.daily(rows, v.START, v.START + 3 * v.DAY)
        self.assertEqual(len(days), 3)
        self.assertIsNone(days[1])
        self.assertEqual(days[2][0][0], v.START + 2 * v.DAY)
        self.assertEqual(v.signals(days[1], v.SLIP), {})

    def test_invalid_page(self):
        row = [v.START * 1000, 100, 101, 99, 100, 1]
        for bad in ([], [row, row], [row[:-1] + ['NaN']], [row[:-1] + [-1]],
                    [[row[0] + 1, *row[1:]]], [[v.END * 1000, *row[1:]]],
                    [[row[0], 102, 101, 99, 100, 1]]):
            with self.assertRaises(ValueError):
                v.normalize_page(bad, v.START)

    def test_offline_checksum_and_reuse(self):
        raw = [[v.START * 1000, 100, 101, 99, 100, 1]]
        with tempfile.TemporaryDirectory() as folder, patch.object(v, 'fetch', return_value=raw) as fetch:
            path = Path(folder) / 'page.json'
            with self.assertRaises(ValueError):
                v.cached_page(path, v.START, False)
            rows = v.cached_page(path, v.START, True)
            self.assertEqual(rows, v.cached_page(path, v.START, False))
            data = json.loads(path.read_text())
            data['raw'][0][-1] += 1
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                v.cached_page(path, v.START, True)
            fetch.assert_called_once_with(v.START)

    def test_untouched_history_and_calendar(self):
        self.assertEqual(v.END, engine.HISTORY)
        rows = [[v.START + i * v.WINDOW * v.DAY + j * v.STEP, *bar[1:], 0]
                for i in range(12) for j, bar in enumerate(rebound(98))]
        result = v.validate(rows)
        self.assertEqual(len(result['windows']), 12)
        self.assertEqual(result['windows'][-1]['last'], '2026-10-23')
        self.assertEqual(len(result['excluded']), 1068)
        self.assertEqual(result['continuous']['filtered']['trades'], 12)
        self.assertTrue(all(w['filtered']['trades'] == 1 for w in result['windows']))

    def test_forecast_uses_only_previous_outcomes(self):
        day = rebound(98)
        sample = v.signals(day, v.SLIP)
        sample['reversion']['net'] = 1.0
        negative = v.signals(day, v.SLIP)
        negative['reversion']['net'] = -4.0
        samples = [sample.copy() for _ in range(60)] + [negative]
        log = v.learn([day] * len(samples), samples)
        self.assertTrue(all(not t['taken'] for t in log[:60]))
        self.assertEqual(log[-1]['estimate'], 1.0)
        self.assertTrue(log[-1]['taken'])
        self.assertEqual(log[-1]['hypothetical_net'], -4.0)

    def test_nearest_neighbours_and_no_signal(self):
        near = [((0, 0, 0, 0), -1)] * 30
        far = [((1, 0, 0, 0), 5)] * 30
        self.assertEqual(v.forecast(far + near, (0, 0, 0, 0)), -1)
        self.assertIsNone(v.forecast(near, (0, 0, 0, 0)))
        self.assertEqual(v.learn([None, flat()], [{}, {}]), [])
