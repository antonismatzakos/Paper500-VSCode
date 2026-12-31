import unittest

from .engine import DAY, normalize, session, signal, summarize

T = 242 * 60


def data():
    rows = {k: [k,100,104,99.9,100,1] for k in range(0,T-120,60)}
    rows[T-120] = [T-120,99.95,100.1,99.8,99.9,1]
    rows[T-60] = [T-60,99.9,100.1,99.9,100,1]
    rows[T] = [T,100,100.2,99.95,100,2]
    rows[T+60] = [T+60,100,100.2,99.95,100,2]
    return rows


class ReclaimTests(unittest.TestCase):
    def test_alignment_and_duplicates(self):
        for raw in ([], [[1,1,1,1,1,1]], [[0,1,1,1,1,1]]*2):
            with self.assertRaises(ValueError):
                normalize(raw,0,60)

    def test_wait_one_minute_after_signal(self):
        r = data()
        pending = session({t:v for t,v in r.items() if t < T},0,T)
        self.assertEqual(pending['status'],'pending')
        self.assertEqual(pending['order']['support'],99.9)
        self.assertEqual(session(r,0,T+120)['position']['entry_at'],T+60)

    def test_require_green_reclaim(self):
        r = data()
        r[T-120][1] = 100.05
        self.assertEqual(signal(r,T)[0],'no_reclaim')

    def test_no_interpolation_in_lookback(self):
        r = data()
        del r[120]
        self.assertEqual(signal(r,T)[0],'gap')

    def test_no_room(self):
        r = data()
        for v in r.values():
            v[2] = 100.3
        self.assertEqual(signal(r,T)[0],'room')

    def test_cancel_before_entry(self):
        r = data()
        r[T][3] = 95
        self.assertEqual(session(r,0,T+120)['counts']['expired'],1)
        r = data()
        r[T+60] = [T+60,103,103,100,100,1]
        self.assertEqual(session(r,0,T+120)['counts']['cancelled'],1)

    def test_both_hit_stop_wins(self):
        r = data()
        r[T+60] = [T+60,100,105,98,101,1]
        result = session(r,0,T+120)
        self.assertEqual(result['trade']['reason'],'stop')
        s = summarize([result],100,100)
        self.assertAlmostEqual(s['net'],s['gross']-s['cost'])
        self.assertLess(s['hold'],500)

    def test_range_can_only_prove_no_exit(self):
        r = data()
        end = T+480
        for t in range(T+120,end,60):
            r[t]=[t,100,100.1,99.9,100,1]
        del r[T+180]
        r[end-60][2]=105
        self.assertEqual(session(r,0,end)['status'],'unresolved')
        self.assertEqual(session(r,0,end,lambda t:[t,100,105,99.9,100,1])['status'],'unresolved')
        ok = session(r,0,end,lambda t:[t,100,100.1,99.9,100,1])
        self.assertEqual(ok['trade']['reason'],'target')
        self.assertEqual(ok['counts']['verified_minutes'],1)

    def test_session_exit(self):
        r = data()
        for t in range(T+120,DAY,60):
            r[t]=[t,100,100.1,99.9,100,1]
        result=session(r,0,DAY)
        self.assertEqual(result['trade']['exit_at'],DAY-900)
        self.assertEqual(result['trade']['reason'],'session')
