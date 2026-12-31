import unittest
from . import engine as g
from research500.test_compare import flat


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.day = flat(1, g.START)
        self.buy = self.day[32][0]
        self.sell = self.day[48][0]

    def test_explicit_exit_before_intrabar_low(self):
        self.day[32][1:] = [102, 102, 101, 101]
        self.day[48][1:] = [103, 105, 80, 95]
        fill = g.execute(self.day, {self.buy: 'BUY', self.sell: 'SELL'})['gpt']
        self.assertEqual(fill['entry_ref'], 102)
        self.assertEqual(fill['exit_ref'], 103)
        self.assertEqual(fill['reason'], 'gpt')
        self.assertAlmostEqual(fill['net'], g.BUDGET * (103*g.SELL / (102*g.BUY) - 1))

    def test_stop_and_gap(self):
        self.day[32][3] = 97
        fill = g.execute(self.day, {self.buy: 'BUY'})['gpt']
        self.assertEqual(fill['exit_ref'], 98)
        self.assertEqual(fill['exit_bar_utc'], fill['entry_utc'])
        self.day[32][3] = 100
        self.day[33][1:] = [92] * 4
        self.assertEqual(g.execute(self.day, {self.buy: 'BUY'})['gpt']['exit_ref'], 92)

    def test_no_overnight_or_reentry(self):
        fill = g.execute(self.day, {self.buy: 'BUY', self.sell: 'HOLD'})['gpt']
        self.assertEqual(fill['exit_bar_utc'], '2023-11-06 23:45')
        self.assertLess(fill['net'], 0)
        self.assertFalse(g.execute(self.day, {self.buy: 'WAIT'}))
        for orders in ({self.buy: 'SELL'}, {self.buy: 'BUY', self.sell: 'BUY'},
                       {self.buy: 'BUY', self.sell: 'SELL', self.day[64][0]: 'BUY'}):
            with self.assertRaises(ValueError):
                g.execute(self.day, orders)

    def test_snapshot_and_revision(self):
        rows = [r + [1] for r in flat(2, g.START - g.DAY)]
        view = g.snapshot(rows, self.buy)
        self.assertEqual(len(view), 96)
        self.assertEqual(view[-1][0], self.buy - g.STEP)
        log = []
        for hour in g.CHECKPOINTS:
            t = g.START + hour * 3600
            log.append(dict(as_of=t, stamp=g.utc(t), reason='test',
                            digest=g.venue.digest(g.snapshot(rows, t))))
        rows[-1][-1] += 5
        g.verify(rows, log, g.START, g.START + g.DAY)
        with self.assertRaises(ValueError):
            g.verify(rows, log[1:], g.START, g.START + g.DAY)
        rows[96][-1] += 5
        with self.assertRaises(ValueError):
            g.verify(rows, log, g.START, g.START + g.DAY)
        with self.assertRaises(ValueError):
            g.snapshot(rows[40:], self.buy)
