import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import paper

from . import engine as b


def raw(t):
    return [t * 1000, '100', '101', '99', '100', '1']


def candles(count=1):
    return [[paper.START + i * 900, 100, 100, 100, 100] for i in range(count * 96)]


class PublicData(unittest.TestCase):
    def test_order_and_exclusive_cutoff(self):
        records = [raw(t) for t in (1800, 900, 0)]
        self.assertEqual([r[0] for r in b.normalize(records, 0, 1800)], [0, 900])

    def test_incomplete_or_duplicate(self):
        for records in [[], [raw(0)], [raw(900)], [raw(0), raw(0), raw(900)]]:
            with self.assertRaises(ValueError):
                b.normalize(records, 0, 1800)

    def test_millisecond_precision_and_alignment(self):
        for offset in (1, 60000):
            row = raw(0)
            row[0] += offset
            with self.assertRaises(ValueError):
                b.normalize([row], 0, 900)

    def test_bad_ohlc_or_api_error(self):
        row = raw(0)
        row[2] = '90'
        for records in [[row], {'error': 'unavailable'}]:
            with self.assertRaises(ValueError):
                b.normalize(records, 0, 900)

    def test_invalid_prices_and_bounds(self):
        for value in (True, None, 'nan', 'inf', '0'):
            row = raw(0)
            row[3] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                b.normalize([row], 0, 900)
        for start, end in [(0.0, 900), (0, 900.0), (1, 900), (0, 901), (900, 0)]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                b.normalize([raw(0)], start, end)

    def test_venue_and_checksum(self):
        with tempfile.TemporaryDirectory() as path:
            f = Path(path) / 'cache.json'
            b.save(f, candles())
            self.assertEqual(b.load(f, paper.START), candles())
            obj = json.loads(f.read_text())
            obj['venue'] = 'Kraken'
            f.write_text(json.dumps(obj))
            with self.assertRaises(ValueError):
                b.load(f, paper.START)
            b.save(f, candles())
            obj = json.loads(f.read_text())
            obj['rows'][0][2] = 105
            f.write_text(json.dumps(obj))
            with self.assertRaises(ValueError):
                b.load(f, paper.START)

    def test_pages(self):
        with patch.object(
            b, 'page', side_effect=[candles(16)[:1440], candles(16)[1440:]]
        ) as reader:
            self.assertEqual(
                b.download(paper.START, paper.START + 16 * paper.DAY), candles(16)
            )
            self.assertEqual(reader.call_count, 2)

    def test_repeat_and_overlap(self):
        rows = candles()
        end = paper.START + paper.DAY
        with patch.object(b, 'download') as reader:
            self.assertEqual(b.extend(rows, end), rows)
            reader.assert_not_called()
            revised = candles(2)
            revised[-97][2] = 150
            reader.return_value = revised[-97:]
            with self.assertRaises(ValueError):
                b.extend(rows, end + paper.DAY)
            reader.return_value = candles(2)[-97:]
            self.assertEqual(b.extend(rows, end + paper.DAY), candles(2))

    def test_cutoff_utc(self):
        self.assertEqual(b.cutoff(paper.START + 86399), paper.START)
        self.assertEqual(b.cutoff(paper.END + 90000), paper.END)


class Replay(unittest.TestCase):
    def test_incomplete_utc_days(self):
        rows = candles(2)
        for partial in (rows[16:96], rows[16:112], rows[:-1]):
            with self.assertRaises(ValueError):
                b.simulate(partial)

    def test_initial_halt(self):
        rows = candles()
        rows[16][2:] = [102, 100, 101]
        for initial in (449, 450):
            with patch.object(b, 'CASH', initial):
                report = b.simulate(rows)
                self.assertTrue(report['halted'])
                self.assertEqual(report['trades'], [])
                self.assertEqual(report['balance'], initial)

    def test_latest_signal_and_entry_bar_stop(self):
        rows = candles(2)
        rows[79][2:] = [102, 100, 101]
        rows[80][3] = 97
        rows[96 + 80][2:] = [102, 100, 101]
        trade, = b.simulate(rows)['trades']
        self.assertEqual(trade['entry_utc'], '2026-12-30 20:00')
        self.assertEqual(trade['exit_bar_utc'], trade['entry_utc'])
        self.assertEqual(trade['exit_ref'], 98)
        self.assertEqual(trade['reason'], 'stop')

    def test_reference_parity(self):
        rows = paper.read_report(paper.REPORT)[:672]
        original = paper.run(rows)
        trial = b.simulate(rows, fee=paper.FEE)
        for key in ('balance', 'hold', 'maxdd', 'fees', 'cost', 'gross'):
            self.assertAlmostEqual(original[key], trial[key])
        self.assertEqual(
            [t['entry_utc'] for t in trial['trades']],
            [t['entry_utc'] for t in original['trades']],
        )

    def test_no_trade(self):
        self.assertEqual(b.simulate(candles())['balance'], 500)
        self.assertEqual(b.simulate([])['days'], 0)

    def test_next_open_and_gap(self):
        rows = candles()
        rows[16][2:] = [102, 100, 101]
        rows[18][1:] = [90, 91, 89, 90]
        report = b.simulate(rows)
        trade = report['trades'][0]
        self.assertTrue(trade['entry_utc'].endswith('04:15'))
        self.assertEqual(trade['exit_ref'], 90)
        self.assertAlmostEqual(
            report['balance'],
            500 + paper.BUDGET * (0.9 * 0.9995 * 0.9975 / (1.0005 * 1.0025) - 1),
        )
        self.assertAlmostEqual(report['gross'] - report['cost'], report['net'])

    def test_halt(self):
        rows = candles(90)
        for i in range(90):
            rows[96 * i + 16][2:] = [102, 100, 101]
            rows[96 * i + 17][3] = 97
        report = b.simulate(rows)
        self.assertTrue(report['halted'])
        self.assertEqual(len(report['trades']), 29)
        self.assertLessEqual(report['balance'], 450)

    def test_fixture(self):
        a, bars = b.history()
        self.assertEqual((len(a), len(bars)), (5760, 672))
        self.assertEqual(a[-1][0] + 900, paper.FIRST)
        self.assertEqual(bars[-1][0] + 900, paper.START)
        self.assertAlmostEqual(b.simulate(bars)['balance'], 501.20498784, places=5)


class Integration(unittest.TestCase):
    def test_reject_future_or_oversized_forward_archive(self):
        from .__main__ import build

        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            for days, now in [(1, paper.START + 86399), (91, paper.END + paper.DAY)]:
                b.save(folder / 'forward.json', candles(days))
                with patch('bitvavo500.__main__.time.time', return_value=now):
                    with self.assertRaises(ValueError):
                        build(folder)
            self.assertFalse((folder / 'summary.json').exists())

    def test_isolated_repeated_daily_report(self):
        from .__main__ import build

        source = paper.REPORT.read_bytes()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            with (
                patch.object(b, 'download', return_value=candles()) as get,
                patch.object(b, 'cutoff', return_value=paper.START + paper.DAY),
            ):
                once = build(folder, True)
                twice = build(folder, True)
                self.assertEqual(once, twice)
                self.assertEqual(get.call_count, 1)
                self.assertEqual(once['forward']['last_day_utc'], '2026-12-30')
                self.assertEqual(once['forward']['trades'], 0)
                self.assertEqual(once['forward']['balance'], 500)
                self.assertEqual(once['history']['days'], 60)
                self.assertEqual(once['history']['last_day_utc'], '2026-12-22')
                self.assertEqual(once['history']['trades'], 35)
                self.assertEqual(once['history']['wins'], 7)
                self.assertAlmostEqual(
                    once['history']['balance'] - once['history']['net'], 500
                )
                self.assertAlmostEqual(
                    once['history']['balance'], 475.4004985, places=5
                )
                self.assertEqual(once['control']['trades'], 3)
        self.assertEqual(paper.REPORT.read_bytes(), source)
