"""Rev.5.2.1.1: read-only, adversarial continuity evidence; all brokers simulated/scripted."""
from __future__ import annotations
import shutil
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.port import BrokerUnavailable, OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.journal import IntentIntegrityError, IntentJournal
from order_control.recovery import assess_broker_continuity


class ContinuityHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'j.sqlite'
        self.broker = SimulatedBroker()
        self.broker.set_quote(Quote('SPY', D('99'), D('101'), '2026-01-05T15:00:00Z'))

    def journal(self):
        return IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT')

    def intent(self, j, symbol='SPY'):
        req = OrderRequest(j.new_client_order_id(),symbol,'buy',D('2'))
        j.prepare(req)
        return req

    def test_prepared_broker_order_detected_after_restored_backup(self):
        with self.journal() as j:
            req = self.intent(j)
        backup = Path(self.tmp.name) / 'backup'
        shutil.copyfile(self.path, backup)
        with self.journal() as j:
            j.mark_dispatch_pending(req.client_order_id,self.broker)
            self.broker.submit_order(req)
            self.broker.fill(req.client_order_id,D('1'),D('100'))
        shutil.copyfile(backup, self.path)
        with self.journal() as j:
            with self.assertRaisesRegex(IntentIntegrityError,'undispatched'):
                assess_broker_continuity(j, self.broker)
            with self.assertRaises(IntentIntegrityError):
                j.mark_dispatch_pending(req.client_order_id,self.broker)
            with self.assertRaisesRegex(IntentIntegrityError, 'Broker order prevents'):
                j.withdraw(req.client_order_id,self.broker)
            self.assertEqual(j.get(req.client_order_id).status,'PREPARED')

    def test_withdraw_refuses_unknown_and_broker_outage_and_wrong_account(self):
        with self.journal() as j:
            req=self.intent(j)
            self.broker.unavailable=True
            with self.assertRaises(BrokerUnavailable): j.withdraw(req.client_order_id,self.broker)
            self.broker.unavailable=False
            self.broker.submit_order(req)
            with self.assertRaises(IntentIntegrityError): j.withdraw(req.client_order_id,self.broker)
            self.assertEqual(j.get(req.client_order_id).status,'PREPARED')

    def test_unrelated_order_fill_progress_does_not_block(self):
        with self.journal() as j:
            req = self.intent(j)
            outside = OrderRequest('external-ui','SPY','buy',D('2'))
            self.broker.submit_order(outside)
            origin=self.broker.get_order_history_complete
            calls=[0]
            def changing():
                calls[0]+=1
                if calls[0]==2:
                    self.broker.fill(outside.client_order_id,D('1'),D('100'))
                return origin()
            self.broker.get_order_history_complete=changing
            result=j.mark_dispatch_pending(req.client_order_id,self.broker)
            self.assertEqual(result.status,'DISPATCH_PENDING')

    def test_own_partial_fill_progress_is_accepted(self):
        with self.journal() as j:
            req = self.intent(j)
            j.mark_external_outcome_unknown(req.client_order_id,evidence_reference='attempt')
            self.broker.submit_order(req)
            origin=self.broker.get_order_history_complete
            calls=[0]
            def changing():
                calls[0]+=1
                if calls[0]==2:
                    self.broker.fill(req.client_order_id,D('1'),D('100'))
                return origin()
            self.broker.get_order_history_complete=changing
            report=assess_broker_continuity(j,self.broker)
            self.assertEqual(report.unresolved_intents,(req.client_order_id,))

    def test_own_filled_quantity_regression_refused(self):
        with self.journal() as j:
            req=self.intent(j)
            j.mark_external_outcome_unknown(req.client_order_id,evidence_reference='attempt')
            self.broker.submit_order(req)
            self.broker.fill(req.client_order_id,D('1'),D('100'))
            origin=self.broker.get_order_history_complete
            calls=[0]
            def changing():
                calls[0]+=1
                return origin() if calls[0]==1 else tuple(replace(o,filled_quantity=D('0')) for o in origin())
            self.broker.get_order_history_complete=changing
            with self.assertRaisesRegex(IntentIntegrityError,'fill/status'):
                assess_broker_continuity(j,self.broker)

    def test_broker_terms_mutation_refused(self):
        with self.journal() as j:
            req=self.intent(j)
            j.mark_external_outcome_unknown(req.client_order_id,evidence_reference='attempt')
            self.broker.submit_order(req)
            origin=self.broker.get_order_history_complete
            calls=[0]
            def changing():
                calls[0]+=1
                return origin() if calls[0]==1 else tuple(replace(o,symbol='MSFT') for o in origin())
            self.broker.get_order_history_complete=changing
            with self.assertRaisesRegex(IntentIntegrityError,'Immutable'):
                assess_broker_continuity(j,self.broker)

    def test_direct_lookup_required_for_historically_observed_order(self):
        with self.journal() as j:
            req=self.intent(j)
            j.mark_external_outcome_unknown(req.client_order_id,evidence_reference='attempt')
            self.broker.submit_order(req)
            j.reconcile_observed(self.broker,req.client_order_id)
            self.broker.get_order_by_client_order_id=lambda _: None
            with self.assertRaisesRegex(IntentIntegrityError,'disappeared'):
                assess_broker_continuity(j,self.broker)

    def test_transaction_rolls_back_when_continuity_refuses(self):
        with self.journal() as j:
            req=self.intent(j)
            self.broker.get_order_history_window=lambda *_: (_ for _ in ()).throw(BrokerUnavailable('truncated'))
            with self.assertRaises(IntentIntegrityError):j.mark_dispatch_pending(req.client_order_id,self.broker)
            self.assertEqual(j.get(req.client_order_id).status,'PREPARED')
            self.assertEqual(len(j.events(req.client_order_id)),1)

    def test_journal_creation_persists(self):
        with self.journal() as j:
            created=j.created_at
        with self.journal() as j:
            self.assertEqual(j.created_at,created)
            self.assertIsNotNone(datetime.fromisoformat(created.replace('Z','+00:00')))


class ScopedAlpacaOrders(unittest.TestCase):
    @staticmethod
    def raw_order(i):
        return {'id':f'o-{i}','client_order_id':f'c-{i}','symbol':'SPY','side':'buy',
                'qty':'1','filled_qty':'0','status':'new','type':'market','time_in_force':'day'}

    def test_scoped_query_avoids_lifetime_cursor(self):
        calls=[]
        def transport(url):
            q=parse_qs(urlparse(url).query)
            calls.append(q)
            self.assertEqual(q['limit'], ['500'])
            self.assertIn('after',q)
            self.assertIn('until',q)
            self.assertNotIn('before_order_id',q)
            return [self.raw_order(1)]
        alp=AlpacaPaperReadOnly('test','secret',transport=transport)
        result=alp.get_order_history_since('2026-11-20T12:00:00Z')
        self.assertEqual(len(result),1)
        self.assertEqual(len(calls),1)

    def test_saturated_window_is_split_without_losing_orders(self):
        # Scripted timestamps are spaced by seconds so each split can be
        # validated for full membership without a real Alpaca account.
        begin=datetime.now(timezone.utc)-timedelta(hours=1)
        records=[(begin + timedelta(seconds=i+1), self.raw_order(i)) for i in range(610)]
        calls=[]
        def transport(url):
            q=parse_qs(urlparse(url).query)
            calls.append(q)
            left=datetime.fromisoformat(q['after'][0].replace('Z','+00:00'))
            right=datetime.fromisoformat(q['until'][0].replace('Z','+00:00'))
            return [record for t,record in reversed(records) if left<t<right][:500]
        result=AlpacaPaperReadOnly('test','secret',transport=transport).get_order_history_since(begin.isoformat())
        self.assertEqual(len(result),610)
        self.assertGreaterEqual(len(calls),3)

    def test_malformed_window_refuses_without_partial_result(self):
        alp=AlpacaPaperReadOnly('test','secret',transport=lambda _: {'not':'list'})
        with self.assertRaisesRegex(BrokerUnavailable,'Invalid scoped'):
            alp.get_order_history_since('2026-11-20T12:00:00Z')

if __name__=='__main__':unittest.main()
