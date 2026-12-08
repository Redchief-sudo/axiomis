"""Adversarial read-only continuity tests; broker is explicitly simulated."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.port import BrokerUnavailable, OrderRequest, TradingDisabled
from broker.simulated import SimulatedBroker
from order_control.journal import IntentIntegrityError, IntentJournal
from order_control.recovery import assess_broker_continuity


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'orders.sqlite'
        self.broker = SimulatedBroker()

    def journal(self):
        return IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT')

    def request(self, journal, qty='2'):
        return OrderRequest(journal.new_client_order_id(), 'SPY', 'buy', D(qty))

    def test_backup_restore_orphan_detected_even_after_fill(self):
        with self.journal() as journal:
            retained_id = journal.journal_id
        backup = Path(self.temp.name) / 'original.copy'
        shutil.copyfile(self.path, backup)
        with self.journal() as journal:
            req = self.request(journal)
            journal.prepare(req)
            self.broker.submit_order(req)
        # restore a valid older journal, retaining its scoped identity
        shutil.copyfile(backup, self.path)
        with self.journal() as journal:
            self.assertEqual(journal.journal_id, retained_id)
            with self.assertRaisesRegex(IntentIntegrityError,'Orphan'):
                assess_broker_continuity(journal, self.broker)

    def test_empty_history_scans_but_never_grants_dispatch(self):
        with self.journal() as journal:
            report = assess_broker_continuity(journal, self.broker)
            self.assertEqual(report.broker_orders_seen, 0)
            self.assertFalse(report.dispatch_authorized)

    def test_local_order_and_matching_broker_history(self):
        with self.journal() as journal:
            req = self.request(journal)
            journal.prepare(req)
            self.broker.submit_order(req)
            with self.assertRaisesRegex(IntentIntegrityError, "undispatched"):
                assess_broker_continuity(journal,self.broker)

    def test_foreign_journal_order_not_adopted(self):
        with self.journal() as journal:
            req = OrderRequest('ax'+'f'*24+'-'+'e'*16,'SPY','buy',D('2'))
            self.broker.submit_order(req)
            report = assess_broker_continuity(journal,self.broker)
            self.assertEqual(report.journal_orders_seen,0)
            self.assertFalse(report.dispatch_authorized)

    def test_complete_history_error_refuses(self):
        self.broker.get_order_history_complete = lambda: (_ for _ in ()).throw(BrokerUnavailable('partial'))
        with self.journal() as journal:
            with self.assertRaises(IntentIntegrityError):
                assess_broker_continuity(journal,self.broker)

    def test_client_lookup_cannot_regress_filled_scoped_history(self):
        with self.journal() as journal:
            req = self.request(journal)
            journal.prepare(req)
            journal.mark_external_outcome_unknown(req.client_order_id, evidence_reference="test-unknown")
            self.broker.submit_order(req)
            original = self.broker.get_order_history_complete
            counter = [0]
            def changing():
                counter[0] += 1
                results = original()
                if counter[0] == 2:
                    return (replace(results[0], status='filled', filled_quantity=D('2')) ,)
                return results
            self.broker.get_order_history_complete = changing
            before = journal.events(req.client_order_id)
            with self.assertRaises(IntentIntegrityError):
                journal.catch_up_continuity(self.broker)
            self.assertEqual(journal.events(req.client_order_id), before)
            self.assertEqual(journal.journal_events(), ())
            self.assertIsNone(journal.scan_checkpoint)

    def test_durable_canceled_order_cannot_reopen_in_scoped_history_after_restart(self):
        with self.journal() as journal:
            req = self.request(journal)
            journal.prepare(req)
            order = self.broker.submit_order(req)
            self.broker.cancel_order(order.order_id)
            journal.reconcile_observed(self.broker, req.client_order_id)
            before = journal.events(req.client_order_id)
            canceled = self.broker.get_order_by_client_order_id(req.client_order_id)

        with self.journal() as reopened:
            for later in (order, canceled):
                # A later matching response cannot erase the earlier contradiction.
                with (self.subTest(later_status=later.status),
                      patch.object(self.broker, 'get_order_history_window',
                                   side_effect=[(order,), (later,)])):
                    with self.assertRaises(IntentIntegrityError):
                        reopened.catch_up_continuity(self.broker)
                    self.assertEqual(reopened.get(req.client_order_id).status, 'BROKER_CANCELED')
                    self.assertEqual(reopened.events(req.client_order_id), before)
                    self.assertEqual(reopened.journal_events(), ())
                    self.assertIsNone(reopened.scan_checkpoint)

    def test_missing_historic_observed_order_refuses(self):
        with self.journal() as journal:
            req=self.request(journal)
            journal.prepare(req)
            self.broker.submit_order(req)
            journal.reconcile_observed(self.broker,req.client_order_id)
            self.broker.orders.clear()
            with self.assertRaisesRegex(IntentIntegrityError,'disappeared'):
                assess_broker_continuity(journal,self.broker)

    def test_dispatch_pending_is_durable_and_cannot_withdraw(self):
        with self.journal() as journal:
            req=self.request(journal)
            journal.prepare(req)
            pending=journal.mark_dispatch_pending(req.client_order_id,self.broker)
            self.assertEqual(pending.status,'DISPATCH_PENDING')
            with self.assertRaises(IntentIntegrityError): journal.withdraw(req.client_order_id,self.broker)
            with self.assertRaises(IntentIntegrityError): journal.mark_dispatch_pending(req.client_order_id,self.broker)
        with self.journal() as journal:
            self.assertEqual(journal.get(req.client_order_id).status,'DISPATCH_PENDING')
            self.assertEqual(assess_broker_continuity(journal,self.broker).unresolved_intents,(req.client_order_id,))
            journal.mark_external_outcome_unknown(req.client_order_id,evidence_reference='unresolved-contact')
        with self.journal() as journal:
            self.assertEqual(journal.get(req.client_order_id).status,'OUTCOME_UNKNOWN')

    def test_existing_broker_order_prevents_dispatch_marker(self):
        with self.journal() as journal:
            req=self.request(journal)
            journal.prepare(req)
            self.broker.submit_order(req)
            with self.assertRaisesRegex(IntentIntegrityError,'undispatched'):
                journal.mark_dispatch_pending(req.client_order_id,self.broker)
            self.assertEqual(journal.get(req.client_order_id).status,'PREPARED')

    def test_orphan_prevents_new_dispatch_marker(self):
        with self.journal() as journal:
            req=self.request(journal)
            journal.prepare(req)
            orphan=OrderRequest('ax'+journal.journal_id+'-'+'a'*16,'SPY','buy',D('2'))
            self.broker.submit_order(orphan)
            with self.assertRaisesRegex(IntentIntegrityError,'Orphan'):
                journal.mark_dispatch_pending(req.client_order_id,self.broker)
            self.assertEqual(journal.get(req.client_order_id).status,'PREPARED')

    def test_trading_remains_disabled(self):
        from broker.alpaca_paper import AlpacaPaperReadOnly
        adapter=AlpacaPaperReadOnly('paper-id','paper-secret',transport=lambda url: {})
        with self.assertRaises(TradingDisabled):
            adapter.submit_order(OrderRequest('x','SPY','buy',D('1')))
        with self.assertRaises(TradingDisabled): adapter.cancel_order('order')
        with self.journal() as journal:
            self.assertFalse(hasattr(journal,'submit_order'))

if __name__=='__main__': unittest.main()
