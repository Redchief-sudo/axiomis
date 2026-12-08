"""Rev.5.2.1.4 read-only, fail-closed unresolved-order and journal-event checks."""
from __future__ import annotations
import json
import sqlite3
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.port import BrokerNotFound, BrokerUnavailable, OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.journal import IntentIntegrityError, IntentJournal
from order_control.recovery import assess_broker_continuity

class UnresolvedContinuityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'intent.db'
        self.broker = SimulatedBroker()
        self.broker.set_quote(Quote('SPY',Decimal('99'),Decimal('101'),'2026-01-05T15:00:00Z'))

    def journal(self):
        return IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT')

    def request(self, journal):
        req = OrderRequest(journal.new_client_order_id(), 'SPY', 'buy', Decimal('5'))
        journal.prepare(req)
        return req

    def test_late_order_seen_by_direct_lookup_after_checkpoint_passes_submission_time(self):
        with self.journal() as j:
            r=self.request(j)
            j.mark_external_outcome_unknown(r.client_order_id,evidence_reference='timeout')
            # Simulates a large progress in read-only catch-up that excludes old
            # order timestamps. The simulator's scan is deliberately empty.
            j.created_at=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat().replace('+00:00','Z')
            j._db.execute('UPDATE journal_meta SET created_at=? WHERE id=1',(j.created_at,))
            calls=[]
            self.broker.get_order_history_window=lambda a,b: (calls.append((a,b)) or ())
            for _ in range(5):
                result=j.catch_up_continuity(self.broker,max_window_seconds=600)
                self.assertEqual(result.status,'ADVANCED')
            assert j.scan_checkpoint is not None
            self.assertGreater(datetime.fromisoformat(j.scan_checkpoint.replace('Z','+00:00')),
                               datetime.now(timezone.utc)-timedelta(minutes=22))
            self.broker.submit_order(r)
            self.broker.fill(r.client_order_id,Decimal('5'),Decimal('100'))
            lookup=[]
            original=self.broker.get_order_by_client_order_id
            self.broker.get_order_by_client_order_id=lambda cid: (lookup.append(cid) or original(cid))
            report=assess_broker_continuity(j,self.broker)
            self.assertIn(r.client_order_id,lookup)
            self.assertIn(r.client_order_id,report.known_owned_order_ids)
            self.assertIn(r.client_order_id,report.unresolved_intents)
            self.assertEqual(j.get(r.client_order_id).status,'OUTCOME_UNKNOWN')

    def test_unobserved_dispatch_pending_is_checked_and_not_found_remains_unresolved(self):
        with self.journal() as j:
            r=self.request(j)
            j.mark_dispatch_pending(r.client_order_id,self.broker)
            observed=[]
            self.broker.get_order_by_client_order_id=lambda cid: (observed.append(cid) or None)
            report=assess_broker_continuity(j,self.broker)
            self.assertEqual(observed,[r.client_order_id])
            self.assertEqual(report.unresolved_intents,(r.client_order_id,))
            self.assertFalse(report.dispatch_authorized)

    def test_direct_lookup_identity_contradiction_refuses(self):
        with self.journal() as j:
            r=self.request(j)
            j.mark_external_outcome_unknown(r.client_order_id,evidence_reference='timeout')
            self.broker.submit_order(r)
            self.broker.get_order_history_window=lambda *_: ()
            actual=self.broker.get_order_by_client_order_id(r.client_order_id)
            self.broker.get_order_by_client_order_id=lambda _: replace(actual, symbol='MSFT')
            with self.assertRaisesRegex(IntentIntegrityError,'inconsistent'):
                assess_broker_continuity(j,self.broker)

    def test_known_id_is_checked_outside_window_after_restart(self):
        with self.journal() as journal:
            req = self.request(journal)
            journal.mark_dispatch_pending(req.client_order_id, self.broker)
            order = self.broker.submit_order(req)
            self.broker.fill(req.client_order_id, Decimal('1'), Decimal('100'))
            observed = journal.reconcile_observed(self.broker, req.client_order_id)
            before = journal.events(req.client_order_id), journal.journal_events(), journal.scan_checkpoint
        self.broker.get_order_history_window = lambda *_: ()

        with self.journal() as reopened:
            responses = (
                {'side_effect': BrokerNotFound('not visible')},
                {'return_value': replace(order, order_id='SIM-OTHER')},
                {'return_value': order},
            )
            for response in responses:
                with self.subTest(response=response), patch.object(self.broker, 'get_order_by_id', **response):
                    with self.assertRaises(IntentIntegrityError):
                        reopened.catch_up_continuity(self.broker)
                    self.assertEqual(reopened.get(req.client_order_id), observed)
                    self.assertEqual((reopened.events(req.client_order_id), reopened.journal_events(),
                                      reopened.scan_checkpoint), before)
            with patch.object(self.broker, 'get_order_by_id', wraps=self.broker.get_order_by_id) as direct:
                report = assess_broker_continuity(reopened, self.broker)
                direct.assert_called_once_with(observed.broker_order_id)
            self.assertEqual(report.unresolved_intents, (req.client_order_id,))
            self.assertFalse(report.dispatch_authorized)

    def test_known_predecessor_cannot_disappear_from_all_sources_after_restart(self):
        with self.journal() as journal:
            req = self.request(journal)
            order = self.broker.submit_order(req)
            self.broker.orders[req.client_order_id] = replace(order, replaces_order_id='SIM-PREDECESSOR')
            journal.reconcile_observed(self.broker, req.client_order_id)
            before = journal.events(req.client_order_id)
        self.broker.orders[req.client_order_id] = order

        with self.journal() as reopened:
            with self.assertRaises(IntentIntegrityError):
                reopened.catch_up_continuity(self.broker)
            self.assertEqual(reopened.events(req.client_order_id), before)
            self.assertEqual(reopened.journal_events(), ())
            self.assertIsNone(reopened.scan_checkpoint)

    def test_combined_direct_reads_respect_shared_request_budget(self):
        with self.journal() as journal:
            for _ in range(51):
                req = self.request(journal)
                self.broker.submit_order(req)
                journal.reconcile_observed(self.broker, req.client_order_id)
            with (patch.object(self.broker, 'get_order_by_id', wraps=self.broker.get_order_by_id) as direct,
                  patch.object(self.broker, 'get_order_by_client_order_id',
                               wraps=self.broker.get_order_by_client_order_id) as by_client):
                with self.assertRaisesRegex(IntentIntegrityError, 'budget exceeded'):
                    journal.catch_up_continuity(self.broker)
                self.assertEqual(direct.call_count + by_client.call_count, 100)
            self.assertEqual(journal.journal_events(), ())
            self.assertIsNone(journal.scan_checkpoint)

    def test_unknown_lookup_failure_refuses_checkpoint_without_commit(self):
        with self.journal() as j:
            r=self.request(j)
            j.mark_external_outcome_unknown(r.client_order_id,evidence_reference='timeout')
            self.broker.get_order_by_client_order_id=lambda _: (_ for _ in ()).throw(BrokerUnavailable('read failed'))
            with self.assertRaises(IntentIntegrityError):
                j.catch_up_continuity(self.broker)
            self.assertIsNone(j.scan_checkpoint)
            self.assertFalse(j.journal_events())

    def test_lookup_budget_101_refuses_all_not_partial(self):
        with self.journal() as j:
            for _ in range(101):
                r=self.request(j)
                j.mark_external_outcome_unknown(r.client_order_id,evidence_reference='timeout')
            with self.assertRaisesRegex(IntentIntegrityError,'budget exceeded'):
                j.catch_up_continuity(self.broker)
            self.assertIsNone(j.scan_checkpoint)
            self.assertFalse(j.journal_events())

    def test_global_events_no_intent_and_reopen_integrity(self):
        with self.journal() as j:
            before=j.catch_up_continuity(self.broker)
            self.assertEqual(before.status,'ADVANCED')
            self.assertEqual(len(j.journal_events()),1)
            self.assertIsNone(j._db.execute("SELECT client_id FROM events WHERE action='CONTINUITY_CHECKPOINT'").fetchone()[0])
            saved=j.scan_checkpoint
        with self.journal() as j:
            self.assertEqual(j.scan_checkpoint,saved)
            self.assertEqual(len(j.journal_events()),1)
            self.assertEqual(j.list_intents(),())

    def test_caught_up_is_not_error_and_no_spurious_event(self):
        with self.journal() as j:
            statuses=[]
            for _ in range(10):
                result=j.catch_up_continuity(self.broker)
                statuses.append(result.status)
                if result.status=='CAUGHT_UP':
                    old_events=j.journal_events()
                    old_checkpoint=j.scan_checkpoint
                    again=j.catch_up_continuity(self.broker)
                    self.assertEqual(again.status,'CAUGHT_UP')
                    self.assertEqual(j.journal_events(),old_events)
                    self.assertEqual(j.scan_checkpoint,old_checkpoint)
                    break
            self.assertIn('CAUGHT_UP',statuses)

    def test_checkpoint_event_rollback_keeps_metadata(self):
        with self.journal() as j:
            original=j._event
            def failing(cid, action, detail):
                if action=='CONTINUITY_CHECKPOINT':
                    raise RuntimeError('simulated transaction interruption')
                return original(cid,action,detail)
            j._event=failing
            with self.assertRaisesRegex(RuntimeError,'interruption'):
                j.catch_up_continuity(self.broker)
            self.assertIsNone(j.scan_checkpoint)
            self.assertEqual(j.journal_events(),())
        with self.journal() as j:
            self.assertIsNone(j.scan_checkpoint)

    def test_schema6_database_is_refused_without_mutating_it(self):
        with self.journal():
            pass
        db=sqlite3.connect(self.path)
        db.execute('UPDATE journal_meta SET schema_version=6')
        db.commit();db.close()
        original=self.path.read_bytes()
        with self.assertRaisesRegex(IntentIntegrityError,'schema'):
            self.journal()
        self.assertEqual(self.path.read_bytes(),original)

if __name__=='__main__': unittest.main()
