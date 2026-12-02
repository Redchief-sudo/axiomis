"""Rev.5.2.2.3 evidence-only replacement-chain tests."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from broker.port import Activity, Order, OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.journal import IntentIntegrityError, IntentJournal, _digest
from order_control.replacement import assess_replacement_chain


class ReplacementChainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'journal.db'
        self.broker = SimulatedBroker()
        self.broker.set_quote(Quote('SPY', Decimal('99'), Decimal('101'), '2026-01-05T15:00:00Z'))
        self.j = IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT')
        self.addCleanup(self.j.close)

    def prepare_chain(self, *, filled='0'):
        req = OrderRequest(self.j.new_client_order_id(), 'SPY', 'buy', Decimal('5'))
        self.j.prepare(req)
        self.req = req
        predecessor = self.broker.submit_order(req)
        self.broker.orders[req.client_order_id] = replace(
            predecessor, status='replaced', replaced_by_order_id='SIM-SECOND',
            filled_quantity=Decimal(filled))
        if Decimal(filled):
            self.broker.activities.append(self.activity('FILL-x', predecessor.order_id, filled))
        self.j.reconcile_observed(self.broker, req.client_order_id)
        self.add_successor()

    def activity(self, fill_id, order_id, qty):
        return Activity(fill_id, order_id, 'SPY', 'buy', Decimal(qty), Decimal('100'),
                        '2026-01-05T15:01:00Z')

    def add_successor(self, *, qty='50', status='new', filled='0', replaced_by=None,
                      order_id='SIM-SECOND', client_id='successor'):
        self.broker.orders[client_id] = Order(order_id, client_id, 'SPY', 'buy',
            Decimal(qty), Decimal(filled), status, None, replaced_by, 'market', 'day')

    def prepare_local_successor(self, fill_id):
        del self.broker.orders['successor']
        req = OrderRequest(self.j.new_client_order_id(), 'SPY', 'buy', Decimal('3'))
        self.j.prepare(req)
        self.add_successor(qty='3', status='partially_filled', filled='0.2',
                           client_id=req.client_order_id)
        self.broker.activities.append(self.activity(fill_id, 'SIM-SECOND', '0.2'))
        return req.client_order_id

    def assess(self):
        return assess_replacement_chain(self.j, self.broker, self.req.client_order_id)

    def test_larger_successor_does_not_release_or_reduce_reservation(self):
        self.prepare_chain()
        result = self.assess()
        self.assertEqual(result.successor_quantity, Decimal('50'))
        self.assertEqual(result.successor_remaining_shares, Decimal('50'))
        self.assertEqual(result.order_ids, ('SIM-1', 'SIM-SECOND'))
        self.assertFalse(result.release_authorized)
        self.assertFalse(result.dispatch_authorized)
        self.assertEqual(self.j.get(self.req.client_order_id).status, 'REPLACED_REVIEW_REQUIRED')

    def test_predecessor_and_successor_fills_count_once(self):
        self.prepare_chain()
        predecessor = self.broker.orders[self.req.client_order_id]
        self.broker.orders[self.req.client_order_id] = replace(predecessor, filled_quantity=Decimal('2'))
        # Original observed record had zero fills; new history can advance.
        self.broker.activities.append(Activity('P-1', 'SIM-1', 'SPY', 'buy', Decimal('2'), Decimal('100'), '2026-01-05T15:01:00Z'))
        self.add_successor(qty='3', status='filled', filled='3')
        self.broker.activities.append(Activity('S-1', 'SIM-SECOND', 'SPY', 'buy', Decimal('3'), Decimal('101'), '2026-01-05T15:02:00Z'))
        result = self.assess()
        self.assertEqual(result.filled_shares, Decimal('5'))
        self.assertEqual(result.verified_fill_ids, ('P-1', 'S-1'))
        self.assertEqual(result.successor_remaining_shares, Decimal('0'))
        self.assertTrue(result.chain_terminal)
        self.assertFalse(result.release_authorized)

    def test_missing_successor_fails_closed(self):
        self.prepare_chain()
        del self.broker.orders['successor']
        with self.assertRaisesRegex(IntentIntegrityError, 'not visible'):
            self.assess()

    def test_wrong_symbol_and_side_refused(self):
        self.prepare_chain()
        original = self.broker.orders['successor']
        for changes in ({'symbol': 'QQQ'}, {'side': 'sell'}):
            with self.subTest(changes=changes):
                self.broker.orders['successor'] = replace(original, **changes)
                with self.assertRaisesRegex(IntentIntegrityError, 'symbol or side'):
                    self.assess()
        self.broker.orders['successor'] = original

    def test_duplicate_activity_across_chain_refused(self):
        self.prepare_chain()
        self.broker.activities.append(Activity('duplicate', 'SIM-1', 'SPY', 'buy', Decimal('1'), Decimal('100'), '2026-01-05T15:01:00Z'))
        self.broker.activities.append(Activity('duplicate', 'SIM-SECOND', 'SPY', 'buy', Decimal('1'), Decimal('100'), '2026-01-05T15:02:00Z'))
        self.broker.orders[self.req.client_order_id] = replace(self.broker.orders[self.req.client_order_id], filled_quantity=Decimal('1'))
        self.broker.orders['successor'] = replace(self.broker.orders['successor'], status='partially_filled', filled_quantity=Decimal('1'))
        with self.assertRaisesRegex(IntentIntegrityError, 'duplicated'):
            self.assess()

    def test_broker_outage_refuses_without_journal_change(self):
        self.prepare_chain()
        initial = self.j.get(self.req.client_order_id)
        self.broker.unavailable = True
        with self.assertRaisesRegex(IntentIntegrityError, 'unavailable'):
            self.assess()
        self.assertEqual(self.j.get(self.req.client_order_id), initial)

    def test_snapshot_mutation_refuses(self):
        self.prepare_chain()
        original = self.broker.get_order_history_complete
        calls = 0
        def changing():
            nonlocal calls
            calls += 1
            rows = original()
            if calls == 2:
                return tuple(replace(o, quantity=Decimal('60')) if o.order_id == 'SIM-SECOND' else o for o in rows)
            return rows
        self.broker.get_order_history_complete = changing
        with self.assertRaisesRegex(IntentIntegrityError, 'changed between reads'):
            self.assess()

    def test_cycle_refuses(self):
        self.prepare_chain()
        self.add_successor(status='replaced', replaced_by='SIM-1')
        with self.assertRaisesRegex(IntentIntegrityError, 'cycle'):
            self.assess()

    def test_restart_preserves_unresolved_status(self):
        self.prepare_chain()
        self.assertEqual(self.assess().successor_quantity, Decimal('50'))
        self.j.close()
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            self.assertEqual(reopened.get(self.req.client_order_id).status, 'REPLACED_REVIEW_REQUIRED')
            self.assertFalse(assess_replacement_chain(reopened, self.broker,
                         self.req.client_order_id).release_authorized)

    def test_reassigned_recorded_predecessor_fill_refused_before_and_after_restart(self):
        self.prepare_chain(filled='1')
        self.add_successor(qty='3', status='partially_filled', filled='1')
        self.broker.activities[:] = [self.activity('FILL-y', 'SIM-1', '1'),
                                    self.activity('FILL-x', 'SIM-SECOND', '1')]
        client_id = self.req.client_order_id
        observed = self.j.get(client_id)
        recorded_events = self.j.events(client_id)
        with self.subTest(phase='before restart'):
            with self.assertRaisesRegex(IntentIntegrityError, 'different broker order'):
                self.assess()

        self.j.close()
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            with self.subTest(phase='after restart'):
                with self.assertRaisesRegex(IntentIntegrityError, 'different broker order'):
                    assess_replacement_chain(reopened, self.broker, client_id)
            self.assertEqual(reopened.get(client_id), observed)
            self.assertEqual(reopened.events(client_id), recorded_events)

    def test_missing_recorded_fill_on_locally_observed_successor_refused(self):
        self.prepare_chain(filled='0.1')
        successor_client_id = self.prepare_local_successor('FILL-y')
        self.j.reconcile_observed(self.broker, successor_client_id)
        self.j.close()
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            assessment = assess_replacement_chain(reopened, self.broker, self.req.client_order_id)
            self.assertEqual(assessment.verified_fill_ids, ('FILL-x', 'FILL-y'))
            self.assertEqual(assessment.filled_shares, Decimal('0.3'))
            self.assertEqual(assessment.successor_remaining_shares, Decimal('2.8'))
            self.assertFalse(assessment.release_authorized)
            self.assertFalse(assessment.dispatch_authorized)
            self.broker.activities[-1] = self.activity('FILL-other', 'SIM-SECOND', '0.2')
            with self.assertRaisesRegex(IntentIntegrityError, 'fill evidence disappeared'):
                assess_replacement_chain(reopened, self.broker, self.req.client_order_id)

    def test_changed_recorded_quantity_refused_with_same_current_order_total(self):
        self.prepare_chain(filled='0.1')
        self.broker.activities[:] = [self.activity('FILL-x', 'SIM-1', '0.04'),
                                    self.activity('FILL-other', 'SIM-1', '0.06')]
        with self.assertRaisesRegex(IntentIntegrityError, 'fill quantity changed'):
            self.assess()

    def test_journal_refuses_duplicate_and_cross_order_ids_without_writing(self):
        self.prepare_chain(filled='0.1')
        client_id = self.prepare_local_successor('FILL-x')
        initial_events = self.j.events(client_id)
        with self.assertRaisesRegex(IntentIntegrityError, 'different broker order'):
            self.j.reconcile_observed(self.broker, client_id)
        self.broker.activities[1:] = [self.activity('FILL-y', 'SIM-SECOND', '0.1')] * 2
        with self.assertRaisesRegex(IntentIntegrityError, 'Duplicate observed fill ID'):
            self.j.reconcile_observed(self.broker, client_id)
        self.assertEqual(self.j.events(client_id), initial_events)
        self.assertEqual(self.j.get(client_id).status, 'PREPARED')
        self.broker.activities[1:] = [self.activity('FILL-y', 'SIM-SECOND', '0.2')]
        self.assertEqual(self.j.reconcile_observed(self.broker, client_id).observed_filled_quantity,
                         Decimal('0.2'))

    def test_restart_refuses_historical_conflict_with_valid_event_hash(self):
        self.prepare_chain(filled='0.1')
        client_id = self.prepare_local_successor('FILL-y')
        self.j.reconcile_observed(self.broker, client_id)
        self.j.close()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            rev, detail, predecessor = conn.execute(
                "SELECT revision,detail,previous_hash FROM events ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            evidence = json.loads(detail)
            evidence['fill_ids'] = ['FILL-x']
            detail = json.dumps(evidence, sort_keys=True, separators=(',', ':'))
            conn.execute('UPDATE events SET detail=?,event_hash=? WHERE revision=?',
                         (detail, _digest(predecessor, rev, client_id, 'OBSERVED', detail), rev))
        with self.assertRaisesRegex(IntentIntegrityError, 'different broker order'):
            with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT'):
                self.fail('Journal reopened with conflicting fill owners')

    def test_excess_fill_cannot_be_rounded_away_in_reconciliation(self):
        self.prepare_chain()
        client_id = self.prepare_local_successor('FILL-y')
        self.broker.activities.append(self.activity('FILL-extra', 'SIM-SECOND', '1e-30'))
        with self.assertRaisesRegex(IntentIntegrityError, 'cannot be reconciled exactly'):
            self.j.reconcile_observed(self.broker, client_id)
        with self.assertRaisesRegex(IntentIntegrityError, 'cannot be reconciled exactly'):
            self.assess()


if __name__ == '__main__':
    unittest.main()
