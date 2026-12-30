import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import paper as p


def day(n=0, signal=True):
    ticks = [[p.START + n*p.DAY + i*p.STEP,100,100,100,100] for i in range(96)]
    if signal:
        ticks[16][2:] = [102,100,101]
    return ticks


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed = p.read_report(p.REPORT)[:672]

    def test_control_separate(self):
        back, view, info = p.summary(self.seed)
        self.assertEqual(len(back['trades']),3)
        self.assertAlmostEqual(back['balance'],498.9543726,places=5)
        self.assertEqual((view['balance'],info['days']),(500,0))

    def test_ignore_unfinished(self):
        data = day()
        payload = {'error':[], 'result':{'XXBTZEUR': data}}
        self.assertEqual(p.parse(payload),data[:-1])

    def test_missing_and_invalid(self):
        for rows in [day()[0:4]+day()[5:],day()+day(),[[0,5,4,2,2]],[[0,2,4,1,float('nan')]]]:
            with self.assertRaises(ValueError):
                p.check(rows)

    def test_no_signal(self):
        self.assertEqual(p.run(day(signal=False))['balance'],500)

    def test_next_open_and_costs(self):
        rows = day()
        rows[17][1:] = [101,101,100,100]
        result = p.run(rows)
        trade = result['trades'][0]
        self.assertEqual(trade['entry_ref'],101)
        self.assertTrue(trade['entry_utc'].endswith('04:15'))
        self.assertTrue(trade['exit_bar_utc'].endswith('23:45'))
        self.assertGreater(result['cost'],result['fees'])
        self.assertAlmostEqual(result['balance'],500+trade['gross']-trade['cost'])

    def test_gap_and_one_trade(self):
        rows = day()
        rows[18][1:] = [89,90,88,89]
        rows[25][1:] = [120,120,119,120]
        result = p.run(rows)
        self.assertEqual(len(result['trades']),1)
        self.assertEqual(result['trades'][0]['exit_ref'],89)
        self.assertLess(result['balance'],497.50)

    def test_stop_on_entry_candle(self):
        rows = day()
        rows[17][3] = 97
        result = p.run(rows)
        self.assertAlmostEqual(result['balance'],497.50)
        self.assertEqual(result['trades'][0]['reason'],'stop')

    def test_no_revisions(self):
        changed = [r[:] for r in self.seed]
        changed[0][2] += 10
        with self.assertRaises(ValueError):
            p.merge(self.seed,changed,p.START)

    def test_outage_and_missing_last(self):
        for part in [day(1),day()[:-1]]:
            with self.assertRaises(ValueError):
                p.merge(self.seed,part,p.START+2*p.DAY)

    def test_repeat_same_update(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/'Paper500.html'
            p.write(self.seed,path)
            with patch('paper.fetch',return_value=day()) as fetch, patch('paper.time.time',return_value=p.START+p.DAY+1):
                first = p.update(path)
                self.assertEqual(first,p.update(path))
                self.assertEqual(first['days'],1)
                fetch.assert_called_once()
            self.assertEqual(p.read_report(path),self.seed+day())

    def test_full_period_halt(self):
        rows = self.seed.copy()
        for i in range(90):
            group = day(i)
            group[17][3] = 97
            rows.extend(group)
        _,result,info = p.summary(rows)
        self.assertTrue(result['halted'])
        self.assertEqual(info['trades'],20)
        self.assertEqual(info['days'],90)
        self.assertEqual(info['last_day_utc'],'2027-03-29')
        self.assertEqual(info['daily_net'],0)

    def test_bad_checksum(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/'Paper500.html'
            p.write(self.seed,path)
            path.write_text(path.read_text(encoding='utf-8').replace('sha256','invalid'),encoding='utf-8')
            with self.assertRaises(ValueError):
                p.read_report(path)


if __name__ == '__main__':
    unittest.main()
