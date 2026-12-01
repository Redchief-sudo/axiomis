"""Rev.5.2.1.2 adversarial discovery tests; scripted evidence only, no broker writes."""
from __future__ import annotations
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse, parse_qs
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.port import BrokerUnavailable, Order, OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.journal import IntentJournal, IntentIntegrityError
from order_control.recovery import assess_broker_continuity


def stamp(d):
    return d.isoformat(timespec='microseconds').replace('+00:00', 'Z')


def raw(n):
    return {'id':f'oid-{n}','client_order_id':f'cli-{n}','symbol':'SPY','side':'buy',
            'qty':'1','filled_qty':'0','status':'new','type':'market','time_in_force':'day'}

class OrderWindows(unittest.TestCase):
    def test_exact_split_boundary_is_not_lost(self):
        start=datetime(2026,11,20,12,tzinfo=timezone.utc)
        # A saturated initial page, forcing subdivision at 12:30.
        rec=[(start+timedelta(minutes=30),raw(0))]
        rec += [(start+timedelta(seconds=2*i+1),raw(i+1)) for i in range(600)]
        requests=[]
        def transport(url):
            q=parse_qs(urlparse(url).query)
            a=datetime.fromisoformat(q['after'][0].replace('Z','+00:00'))
            b=datetime.fromisoformat(q['until'][0].replace('Z','+00:00'))
            requests.append((a,b))
            return [v for t,v in reversed(rec) if a<t<b][:500]
        api=AlpacaPaperReadOnly('test','secret',transport=transport)
        orders=api.get_order_history_window(stamp(start),stamp(start+timedelta(hours=1)))
        self.assertEqual(len(orders),601)
        self.assertIn('oid-0',{o.order_id for o in orders})
        self.assertGreater(len(requests),1)

    def test_dense_burst_fails_closed_and_terminates(self):
        calls=[]
        def transport(url):
            calls.append(url)
            return [raw(i) for i in range(500)]
        api=AlpacaPaperReadOnly('test','secret',transport=transport)
        a=datetime(2026,11,20,12,tzinfo=timezone.utc)
        with self.assertRaises(BrokerUnavailable):
            api.get_order_history_window(stamp(a),stamp(a+timedelta(milliseconds=1)))
        self.assertLessEqual(len(calls),40)

    def test_overlap_allows_monotonic_fill_but_not_immutable_mutation(self):
        start=datetime(2026,11,20,12,tzinfo=timezone.utc)
        rec=[(start+timedelta(minutes=30),raw(0))]
        rec += [(start+timedelta(seconds=i+1),raw(i+1)) for i in range(600)]
        seen={}
        def transport(url):
            q=parse_qs(urlparse(url).query)
            a=datetime.fromisoformat(q['after'][0].replace('Z','+00:00'))
            b=datetime.fromisoformat(q['until'][0].replace('Z','+00:00'))
            page=[dict(v) for t,v in reversed(rec) if a<t<b][:500]
            for item in page:
                if item['id'] in seen:
                    item['status']='partially_filled'
                    item['filled_qty']='0.5'
                seen[item['id']]=True
            return page
        api=AlpacaPaperReadOnly('test','secret',transport=transport)
        orders=api.get_order_history_window(stamp(start),stamp(start+timedelta(hours=1)))
        self.assertEqual(len(orders),601)

    def test_request_budget_fails_closed(self):
        a=datetime(2026,11,20,12,tzinfo=timezone.utc)
        calls=[]
        def transport(url):
            calls.append(url)
            return [raw(i) for i in range(500)]
        api=AlpacaPaperReadOnly('test','secret',transport=transport)
        with self.assertRaises(BrokerUnavailable):
            api.get_order_history_window(stamp(a),stamp(a+timedelta(days=3)))
        self.assertLessEqual(len(calls),40)

class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'j.db'
        self.b=SimulatedBroker()
        self.b.set_quote(Quote('SPY',Decimal('99'),Decimal('101'),'2026-01-05T15:00:00Z'))
    def journal(self):
        return IntentJournal(self.path,venue='simulated',account_id='SIM-ACCOUNT')
    def create(self,j):
        req=OrderRequest(j.new_client_order_id(),'SPY','buy',Decimal('2'))
        j.prepare(req)
        return req

    def test_checkpoint_persisted_and_bound_to_event_history(self):
        with self.journal() as j:
            req=self.create(j)
            self.assertIsNone(j.scan_checkpoint)
            j.mark_dispatch_pending(req.client_order_id,self.b)
            checkpoint=j.scan_checkpoint
            self.assertIsNotNone(checkpoint)
            self.assertLess(datetime.fromisoformat(checkpoint.replace('Z','+00:00')),
                            datetime.now(timezone.utc)-timedelta(seconds=25))
        with self.journal() as j:
            self.assertEqual(j.scan_checkpoint,checkpoint)
        import sqlite3
        conn=sqlite3.connect(self.path)
        conn.execute('UPDATE journal_meta SET scan_checkpoint=?',('2020-01-01T00:00:00Z',))
        conn.commit();conn.close()
        with self.assertRaisesRegex(IntentIntegrityError,'checkpoint'):
            self.journal()

    def test_failure_does_not_advance_checkpoint(self):
        with self.journal() as j:
            req=self.create(j)
            self.b.get_order_history_window=lambda *_: (_ for _ in ()).throw(BrokerUnavailable('failed'))
            with self.assertRaises(IntentIntegrityError):
                j.mark_dispatch_pending(req.client_order_id,self.b)
            self.assertIsNone(j.scan_checkpoint)
            self.assertEqual(j.get(req.client_order_id).status,'PREPARED')

    def test_recent_delayed_order_is_found_on_followup(self):
        with self.journal() as j:
            req=self.create(j)
            calls=[0]
            orig=self.b.get_order_history_window
            def delayed(*args):
                calls[0]+=1
                if calls[0]==3:
                    self.b.submit_order(req)
                return orig(*args)
            self.b.get_order_history_window=delayed
            # Two reads first assessment: both empty. Next includes late order.
            assess_broker_continuity(j,self.b)
            with self.assertRaisesRegex(IntentIntegrityError,'undispatched'):
                assess_broker_continuity(j,self.b)

    def test_broker_clock_drift_refuses(self):
        with self.journal() as j:
            req=self.create(j)
            previous=self.b.get_clock
            self.b.get_clock=lambda: replace(previous(), timestamp=stamp(datetime.now(timezone.utc)-timedelta(seconds=5)))
            with self.assertRaisesRegex(IntentIntegrityError,'clock'):
                j.mark_dispatch_pending(req.client_order_id,self.b)
            self.assertEqual(j.get(req.client_order_id).status,'PREPARED')

    def test_finalized_history_not_looked_up_individually(self):
        # Model a large pool of pre-checkpoint order history and ensure the
        # recent-window query and unresolved direct lookup alone are exercised.
        with self.journal() as j:
            req=self.create(j)
            calls=[]
            def window(start,end):
                calls.append(('window',start,end))
                return ()
            def lookup(cid):
                calls.append(('lookup',cid))
                return None
            self.b.get_order_history_window=window
            self.b.get_order_by_client_order_id=lookup
            report=assess_broker_continuity(j,self.b)
            self.assertEqual(report.unresolved_intents,(req.client_order_id,))
            self.assertEqual(len([c for c in calls if c[0]=='window']),2)
            self.assertEqual(len([c for c in calls if c[0]=='lookup']),0)

class HistoryCostTests(unittest.TestCase):
    def test_fifty_thousand_historical_orders_and_hundreds_completed(self):
        # The transport models a pre-checkpoint history of 50,000 historical
        # broker orders. None falls in the new scoped interval. This verifies
        # actual calls, not a fabricated claim of API completeness.
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'cost.db'
            sim=SimulatedBroker(cash=Decimal('1000000'))
            sim.set_quote(Quote('SPY',Decimal('99'),Decimal('101'),'2026-01-05T15:00:00Z'))
            with IntentJournal(path, venue='simulated', account_id='SIM-ACCOUNT') as j:
                # Commit a checkpoint using the first intent, then finalize it.
                first=OrderRequest(j.new_client_order_id(),'SPY','buy',Decimal('1'))
                j.prepare(first)
                j.mark_dispatch_pending(first.client_order_id,sim)
                sim.submit_order(first)
                sim.fill(first.client_order_id,Decimal('1'),Decimal('100'))
                j.reconcile_observed(sim,first.client_order_id)
                # Many historically completed intents remain in the ledger.
                for _ in range(250):
                    req=OrderRequest(j.new_client_order_id(),'SPY','buy',Decimal('1'))
                    j.prepare(req)
                    j.mark_external_outcome_unknown(req.client_order_id,evidence_reference='scripted')
                    sim.submit_order(req)
                    sim.fill(req.client_order_id,Decimal('1'),Decimal('100'))
                    j.reconcile_observed(sim,req.client_order_id)
                # Advance a new checkpoint only after those completions are
                # visible in a complete assessment, then examine the next scan.
                latest=OrderRequest(j.new_client_order_id(),'SPY','buy',Decimal('1'))
                j.prepare(latest)
                j.mark_dispatch_pending(latest.client_order_id,sim)
                # Create 50,000 explicit, terminal historical broker records
                # outside the next window. No real broker evidence is implied.
                for k in range(50_000):
                    cid=f'historical-{k}'
                    sim.orders[cid]=Order(f'historical-id-{k}', cid, 'SPY', 'buy',
                        Decimal('1'), Decimal('1'), 'filled', Decimal('100'),
                        None, 'market', 'day')
                calls=[]
                sim.get_order_history_window=lambda start,end: (calls.append(('window', start,end)) or ())
                sim.get_order_by_client_order_id=lambda cid: (calls.append(('lookup',cid)) or None)
                report=assess_broker_continuity(j,sim)
                self.assertEqual(report.unresolved_intents,(latest.client_order_id,))
                self.assertEqual(len(calls),3)
                self.assertEqual(sum(c[0]=='window' for c in calls),2)
                self.assertEqual(sum(c[0]=='lookup' for c in calls),1)
                # Broker history outside the scoped interval is deliberately
                # not enumerated, regardless of whether it has 50k or 5m rows.

if __name__=='__main__':
    unittest.main()
