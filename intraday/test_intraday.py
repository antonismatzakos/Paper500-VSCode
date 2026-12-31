import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from . import engine as e, market as m, __main__ as cli


def bars(n):
    return [[60*i, 100, 101, 99, 100, 1] for i in range(n)]


def answer(action='BUY'):
    return dict(action=action, stop=99 if action == 'BUY' else 0,
                target=104 if action == 'BUY' else 0,
                reason='pullback', trigger='volume', invalidation='breakdown')


SNAP = dict(cutoff=0, observed=1, micro=dict(ask=100, bid=99.99),
            frames={'2': {'close': 100}}, digest='abc')


class DataTests(unittest.TestCase):
    def test_alignment_and_partial(self):
        rows = bars(8)[1:]
        rows[2][4] = 100.5
        self.assertEqual(m.aggregate(rows, 2), [[120,100,101,99,100.5,2],
                                                 [240,100,101,99,100,2],
                                                 [360,100,101,99,100,2]])
        self.assertEqual(m.aggregate(rows, 5), [])
        with self.assertRaises(ValueError):
            m.aggregate([rows[1], rows[3]], 2)

    def test_sort_exclude_unfinished_reject_missing_duplicate(self):
        raw = [[t*1000, *r] for t, *r in bars(4)][::-1]
        self.assertEqual(m.candles(raw, 60, 180, 3), bars(3))
        for bad in [raw[:-1], raw+raw[-1:], raw+[[33000,100,101,99,100,1]],
                    raw[0:3]+[[0,100,101,99,100,float('nan')]]]:
            with self.assertRaises(ValueError):
                m.candles(bad, 60, 180, 3)

    def test_indicators_exclude_current_level(self):
        r = bars(80)
        self.assertEqual(m.study(r)['rsi14'], 50)
        self.assertEqual(m.study(r)['pattern'], 'Doji')
        r[-2][4] = 99
        r[-1][1:] = [99, 105, 99, 104, 3]
        f = m.study(r)
        self.assertEqual(f['resistance'], 101)
        self.assertEqual(f['structure'], 'breakout')
        self.assertEqual(f['volume_ratio'], 3)
        self.assertEqual(f['pattern'], 'Bullish engulfing')

    def test_book_and_takers_weighted_by_btc(self):
        book = dict(market='BTC-EUR', bids=[[99,3]], asks=[[100,2]])
        trades = [dict(id=1,timestamp=1500,amount=1,side='buy'),
                  dict(id=2,timestamp=1000,amount=3,side='sell')]
        sample = m.micro(book, trades, 2)
        self.assertEqual(sample['book_share'], .6)
        self.assertEqual(sample['buy_share'], .25)
        for t in (1, 200):
            with self.assertRaises(ValueError):
                m.micro(book, trades, t)
        book['asks'] = [[98, 1]]
        with self.assertRaises(ValueError):
            m.micro(book, trades, 2)


class PositionTests(unittest.TestCase):
    def setUp(self):
        self.s = e.initial()
        self.item = e.decide(self.s, SNAP, answer(), 3)

    def trade(self, row):
        e.advance(self.s, [row], row[0]+60)
        return self.s['trades'][-1]

    def test_future_fill_and_stop_first(self):
        self.assertEqual(self.item['due'], 60)
        self.assertIsNone(self.s['position'])
        trade = self.trade([60,100,106,98,101,1])
        self.assertEqual(trade['reason'], 'stop')
        self.assertAlmostEqual(trade['net'], -trade['loss'])
        self.assertAlmostEqual(trade['net']+trade['cost'], -1/e.BUY)
        self.assertAlmostEqual(self.s['balance'], 500+trade['net'])

    def test_gap_cancels_unattractive_entry(self):
        e.advance(self.s, [[60,103,103,100,102,1]], 120)
        self.assertEqual(len(self.s['events']), 1)
        self.assertIsNone(self.s['pending'])
        self.assertIsNone(self.s['position'])

    def test_gap_stop_and_no_duplicate(self):
        e.advance(self.s, [[60,100,101,100,100,1]], 120)
        t = self.trade([120,94,105,90,100,1])
        self.assertEqual(t['reason'], 'gap')
        self.assertEqual(t['exit_price'], 94)
        e.advance(self.s, bars(5), 300)
        self.assertEqual(len(self.s['trades']), 1)

    def test_target(self):
        t = self.trade([60,100,105,100,103,1])
        self.assertAlmostEqual(t['net'], t['gain'])
        self.assertEqual(t['reason'], 'target')

    def test_discretionary_exit(self):
        e.advance(self.s, [[60,100,101,100,100,1]], 120)
        snap = dict(SNAP, cutoff=120, observed=121)
        e.decide(self.s, snap, answer('SELL'), 122)
        e.advance(self.s, [[120,100,101,100,101,1],[180,102,105,98,101,1]], 240)
        self.assertEqual(self.s['trades'][0]['reason'], 'GPT')
        self.assertEqual(self.s['trades'][0]['exit_price'], 102)

    def test_flat(self):
        self.s['pending']['due'] = e.FLAT-60
        e.advance(self.s, [[e.FLAT-60,100,101,100,101,1],[e.FLAT,101,104,97,100,1]], e.FLAT+60)
        self.assertEqual(self.s['trades'][0]['reason'], 'session')
        with self.assertRaises(ValueError):
            e.guard(self.s, e.FLAT, 100, 99, 104)

    def test_guardrails(self):
        for price, stop, target in [(100,99,102),(100,99,float('inf')),(100,102,104)]:
            with self.assertRaises(ValueError):
                e.guard(self.s, 60, price, stop, target)
        self.assertLessEqual(e.guard(self.s, 60, 100, 96, 110)['loss'], 2.50)
        for nets in ([-5], [1]*e.MAX_TRADES):
            self.s['trades'] = [dict(exit_at=60,net=n) for n in nets]
            with self.assertRaises(ValueError):
                e.guard(self.s, 120, 100, 99, 104)
            self.assertTrue(e.guard(self.s, 86520, 100, 99, 104))

    def test_stale_and_impossible_decisions(self):
        for action, t in [('HOLD',5),('SELL',5),('BUY',95),('WAIT',0)]:
            with self.assertRaises(ValueError):
                e.decide(e.initial(), SNAP, answer(action), t)

    def test_missing_settlement(self):
        with self.assertRaises(ValueError):
            e.advance(self.s, [], 120)


class LedgerTests(unittest.TestCase):
    def test_single_writer_and_export(self):
        with tempfile.TemporaryDirectory() as work, patch.object(cli, 'LOCAL', Path(work)), \
                patch.object(m,'snapshot',return_value=(SNAP, [])), patch('time.time',return_value=3):
            db = cli.connect()
            cli.scan(db)
            with self.assertRaises(ValueError):
                cli.record(db,'wrong',answer(),'test')
            result = cli.record(db,'abc',answer(),'test')
            with self.assertRaises(ValueError):
                cli.record(db,'abc',answer(),'test')
            with self.assertRaises(ValueError):
                cli.scan(db)
            self.assertEqual(json.loads((Path(work)/'session.json').read_text()),result)
            self.assertEqual(result['decision']['due'],60)
            db.close()


class ModelTests(unittest.TestCase):
    @patch.object(cli.shutil, 'which', return_value='/test/codex')
    @patch.object(cli.subprocess, 'run')
    def test_optional_chatgpt_adapter(self, run, which):
        run.side_effect = [Mock(stdout='', stderr='Logged in using ChatGPT'),
                           Mock(stdout=json.dumps(answer('WAIT')))]
        snapshot = dict(SNAP, frames={'2': m.study(bars(60))})
        report = dict(snapshot=snapshot, state=e.initial(), equity=500, history=[])
        self.assertEqual(cli.codex(report), answer('WAIT'))
        cmd = run.call_args.args[0]
        self.assertIn('--output-schema', cmd)
        self.assertIn('read-only', cmd)
        self.assertNotIn('OPENAI_API_KEY', run.call_args.kwargs['env'])

    @patch.object(cli.shutil, 'which', return_value='/test/codex')
    @patch.object(cli.subprocess, 'run')
    def test_no_api_fallback(self, run, which):
        run.return_value = Mock(stdout='Other sign-in', stderr='')
        with self.assertRaises(ValueError):
            cli.codex({})
        self.assertEqual(run.call_count, 1)


class BalancedTests(unittest.TestCase):
    def test_partial_size_and_floor(self):
        for target in [102.3, 102.4]:
            with self.assertRaises(ValueError):
                e.guard(e.initial(), 60, 100, 99, target)
        p = e.guard(e.initial(), 60, 100, 99, 102.6)
        self.assertTrue(p['reduced'])
        self.assertEqual(p['stake'], 50)
        self.assertLessEqual(p['loss'], 1.25)
        self.assertEqual(e.guard(e.initial(),60,100,99,104)['stake'], 100)
        self.assertLessEqual(e.guard(e.initial(),60,100,96,106)['loss'], 1.25)

    def test_favorable_gap_does_not_increase_order(self):
        state = e.initial()
        item = e.decide(state, SNAP, dict(answer(),target=102.6), 3)
        self.assertEqual(item['plan']['stake'], 50)
        e.advance(state, [[60,99.5,100,99.2,100,1]], 120)
        self.assertEqual(state['position']['stake'], 50)
        self.assertAlmostEqual(state['position']['gain'],50*(102.6*e.SELL/(99.5*e.BUY)-1))

    def test_adverse_gap_can_cut_stake(self):
        state = e.initial()
        e.decide(state, SNAP, answer(), 3)
        e.advance(state, [[60,100.55,101,100,100,1]], 120)
        self.assertEqual(state['position']['stake'], 50)

    def test_watch_never_places_an_order(self):
        r = bars(60)
        r[-1][2:5] = [102,99.8,102]
        frames = {'2': m.study(r), '15': {'resistance':102},
                  '60': {'resistance':110, 'atr14':4, 'trend':'up'}}
        watch = e.reference(frames,102)
        self.assertEqual(watch['setup'],'breakout')
        self.assertEqual(watch['plan']['target'],110)
        self.assertTrue(watch['eligible'])
        self.assertNotIn('action', watch)
        frames['60']['atr14'] = 1
        self.assertFalse(e.reference(frames,102)['eligible'])
        self.assertIsNone(e.reference(frames,111)['plan'])

    def test_native_intervals_and_closed_minutes(self):
        def fake(n, cutoff, size):
            self.assertEqual(size, 200 if n == 1 else 100)
            end = cutoff//(n*60)*n*60
            return [[end-(size-i)*n*60,100,101,99,100,n] for i in range(size)]
        with patch.object(m,'get', return_value={}), patch.object(m,'micro',return_value={}), \
             patch.object(m,'fetch_bars',side_effect=fake), patch('time.time',return_value=2000010):
            snap, rows = m.snapshot()
        self.assertEqual(len(rows),200)
        for k,f in snap['frames'].items():
            step = int(k)*60
            self.assertEqual(f['bars'][-1][0]+step, snap['cutoff']//step*step)
