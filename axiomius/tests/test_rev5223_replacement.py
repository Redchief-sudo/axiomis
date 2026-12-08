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
from unittest.mock import patch

from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.port import Activity, BrokerNotFound, Order, OrderRequest, Quote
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

    def prepare_chain(self, *, filled='0', predecessor_fills=None):
        req = OrderRequest(self.j.new_client_order_id(), 'SPY', 'buy', Decimal('5'))
        self.j.prepare(req)
        self.req = req
        predecessor = self.broker.submit_order(req)
        self.broker.orders[req.client_order_id] = replace(
            predecessor, status='replaced', replaced_by_order_id='SIM-SECOND',
            filled_quantity=Decimal(filled), filled_avg_price=Decimal('100') if Decimal(filled) else None)
        if predecessor_fills is None:
            predecessor_fills = (('FILL-x', filled),) if Decimal(filled) else ()
        self.broker.activities.extend(self.activity(fill_id, predecessor.order_id, qty)
                                      for fill_id, qty in predecessor_fills)
        self.j.reconcile_observed(self.broker, req.client_order_id)
        self.add_successor()

    def activity(self, fill_id, order_id, qty):
        return Activity(fill_id, order_id, 'SPY', 'buy', Decimal(qty), Decimal('100'),
                        '2026-01-05T15:01:00Z')

    def add_successor(self, *, qty='50', status='new', filled='0', replaced_by=None,
                      order_id='SIM-SECOND', client_id='successor', replaces='SIM-1'):
        self.broker.orders[client_id] = Order(order_id, client_id, 'SPY', 'buy',
            Decimal(qty), Decimal(filled), status, Decimal('100') if Decimal(filled) else None,
            replaced_by, 'market', 'day', replaces)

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

    def rewrite_last_observation(self, edit):
        """Construct a deterministic historical event fixture using a scratch journal."""
        self.j.close()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            rev, client_id, action, detail, predecessor = conn.execute(
                "SELECT revision,client_id,action,detail,previous_hash "
                "FROM events ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            self.assertEqual(action, 'OBSERVED')
            evidence = json.loads(detail)
            edit(evidence)
            detail = json.dumps(evidence, sort_keys=True, separators=(',', ':'))
            conn.execute('UPDATE events SET detail=?,event_hash=? WHERE revision=?',
                         (detail, _digest(predecessor, rev, client_id, action, detail), rev))
        return detail

    @staticmethod
    def legacy_observation(evidence):
        evidence['fill_ids'] = [fill_id for fill_id, _ in evidence.pop('fills')]
        evidence.pop('replaces_order_id', None)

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
        self.broker.orders[self.req.client_order_id] = replace(predecessor, filled_quantity=Decimal('2'), filled_avg_price=Decimal('100'))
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

    def test_history_parser_preserves_both_links(self):
        payload = {'id': 'SIM-SECOND', 'client_order_id': 'successor',
                   'symbol': 'SPY', 'side': 'buy', 'qty': '5', 'filled_qty': '0',
                   'status': 'replaced', 'type': 'market', 'time_in_force': 'day',
                   'replaces': 'SIM-1', 'replaced_by': 'SIM-THIRD'}
        def transport(url):
            return [] if 'before_order_id=' in url else [payload]

        broker = AlpacaPaperReadOnly('fixture-key', 'fixture-secret', transport=transport)
        order, = broker.get_order_history_complete()
        self.assertEqual((order.replaces_order_id, order.replaced_by_order_id),
                         ('SIM-1', 'SIM-THIRD'))

    def test_incomplete_or_conflicting_reverse_link_refused_after_restart(self):
        self.prepare_chain()
        client_id = self.req.client_order_id
        original = self.broker.orders['successor']
        events = self.j.events(client_id)
        self.j.close()
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            for backlink in (None, 'SIM-UNRELATED'):
                with self.subTest(backlink=backlink):
                    self.broker.orders['successor'] = replace(original, replaces_order_id=backlink)
                    with self.assertRaises(IntentIntegrityError):
                        assess_replacement_chain(reopened, self.broker, client_id)
                    self.assertEqual(reopened.events(client_id), events)

    def test_direct_lookup_missing_or_conflicting_preserves_unresolved_state(self):
        self.prepare_chain()
        events = self.j.events(self.req.client_order_id)
        lookup = self.broker.get_order_by_id

        def lookup_with_conflict(order_id):
            order = lookup(order_id)
            if order_id == 'SIM-SECOND':
                return replace(order, replaces_order_id='SIM-UNRELATED')
            return order

        for evidence in ({'side_effect': BrokerNotFound('not visible')},
                         {'side_effect': lookup_with_conflict}):
            with self.subTest(evidence=evidence), patch.object(self.broker, 'get_order_by_id', **evidence):
                with self.assertRaises(IntentIntegrityError):
                    self.assess()
        self.assertEqual(self.j.events(self.req.client_order_id), events)

    def test_recorded_reverse_link_cannot_change_or_disappear_after_restart(self):
        self.prepare_chain()
        client_id = self.prepare_local_successor('FILL-linked')
        self.j.reconcile_observed(self.broker, client_id)
        events = self.j.events(client_id)
        original = self.broker.orders[client_id]
        self.j.close()
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            for backlink in (None, 'SIM-UNRELATED'):
                with self.subTest(backlink=backlink):
                    self.broker.orders[client_id] = replace(original, replaces_order_id=backlink)
                    with self.assertRaises(IntentIntegrityError):
                        reopened.reconcile_observed(self.broker, client_id)
                    self.assertEqual(reopened.events(client_id), events)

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
        self.broker.orders[self.req.client_order_id] = replace(
            self.broker.orders[self.req.client_order_id], filled_quantity=Decimal('1'), filled_avg_price=Decimal('100'))
        self.add_successor(status='partially_filled', filled='1')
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
        self.broker.orders[self.req.client_order_id] = replace(
            self.broker.orders[self.req.client_order_id], replaces_order_id='SIM-THIRD')
        self.add_successor(status='replaced', replaced_by='SIM-THIRD')
        self.add_successor(order_id='SIM-THIRD', client_id='third', replaces='SIM-SECOND',
                           status='replaced', replaced_by='SIM-1')
        with self.assertRaisesRegex(IntentIntegrityError, 'cycle'):
            self.assess()

    def test_newly_visible_tail_requires_reciprocal_chain_and_remains_read_only(self):
        self.prepare_chain()
        self.add_successor(status='replaced', replaced_by='SIM-THIRD')
        events = self.j.events(self.req.client_order_id)
        with self.assertRaisesRegex(IntentIntegrityError, 'not visible'):
            self.assess()
        self.add_successor(order_id='SIM-THIRD', client_id='third', replaces='SIM-SECOND',
                           status='canceled')
        report = self.assess()
        self.assertEqual(report.order_ids, ('SIM-1', 'SIM-SECOND', 'SIM-THIRD'))
        self.assertTrue(report.chain_terminal)
        self.assertFalse(report.release_authorized)
        self.assertFalse(report.dispatch_authorized)
        self.assertEqual(self.j.events(self.req.client_order_id), events)

    def test_duplicate_forward_or_reverse_claim_to_a_chain_order_refused(self):
        self.prepare_chain()
        for changes in ({'status': 'replaced', 'replaced_by': 'SIM-SECOND', 'replaces': None},
                        {'replaces': 'SIM-1'}):
            with self.subTest(changes=changes):
                self.add_successor(order_id='SIM-EXTRA', client_id='extra', **changes)
                with self.assertRaisesRegex(IntentIntegrityError, 'duplicated'):
                    self.assess()

    def test_reopen_rejects_backlink_regression_even_with_a_valid_event_hash(self):
        self.prepare_chain()
        client_id = self.prepare_local_successor('FILL-linked')
        self.j.reconcile_observed(self.broker, client_id)
        original = self.broker.orders[client_id]
        self.broker.orders[client_id] = replace(original, filled_quantity=Decimal('0.4'))
        self.broker.activities.append(self.activity('FILL-later', 'SIM-SECOND', '0.2'))
        self.j.reconcile_observed(self.broker, client_id)
        self.rewrite_last_observation(lambda evidence: evidence.pop('replaces_order_id'))
        with self.assertRaisesRegex(IntentIntegrityError, 'predecessor changed or disappeared'):
            IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT')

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

    def test_equal_total_fill_quantity_swap_refused_before_and_after_restart(self):
        self.prepare_chain(filled='1', predecessor_fills=(('FILL-A', '0.4'), ('FILL-B', '0.6')))
        client_id = self.req.client_order_id
        record = self.j.get(client_id)
        event_history = self.j.events(client_id)
        self.assertEqual(self.assess().filled_shares, Decimal('1'))
        self.broker.activities[:] = [self.activity('FILL-A', 'SIM-1', '0.6'),
                                    self.activity('FILL-B', 'SIM-1', '0.4')]

        def assert_unchanged_after_refusal(journal, phase):
            with self.subTest(operation='assess replacement', phase=phase):
                with self.assertRaisesRegex(IntentIntegrityError, 'fill quantity changed'):
                    assess_replacement_chain(journal, self.broker, client_id)
            with self.subTest(operation='record observation', phase=phase):
                with self.assertRaisesRegex(IntentIntegrityError, 'fill quantity changed'):
                    journal.reconcile_observed(self.broker, client_id)
            self.assertEqual(journal.get(client_id), record)
            self.assertEqual(journal.events(client_id), event_history)

        assert_unchanged_after_refusal(self.j, 'before restart')
        self.j.close()
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            assert_unchanged_after_refusal(reopened, 'after restart')

    def test_quantity_evidence_preserves_exact_totals_through_growth_and_retry(self):
        self.prepare_chain(filled='1', predecessor_fills=(
            ('FILL-A', '0.123456789'), ('FILL-B', '0.876543211'),
        ))
        client_id = self.prepare_local_successor('FILL-C')
        self.j.reconcile_observed(self.broker, client_id)
        order = self.broker.orders[client_id]
        self.broker.orders[client_id] = replace(order, filled_quantity=Decimal('0.300000001'))
        self.broker.activities.append(self.activity('FILL-D', order.order_id, '0.100000001'))
        record = self.j.reconcile_observed(self.broker, client_id)
        events = self.j.events(client_id)
        self.assertEqual(record.observed_filled_quantity, Decimal('0.300000001'))
        self.assertEqual(json.loads(events[-1][2])['fills'],
                         [['FILL-C', '0.2'], ['FILL-D', '0.100000001']])
        self.broker.activities.reverse()
        self.broker.activities[1] = replace(self.broker.activities[1], quantity=Decimal('0.2000'))
        self.j.close()
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            self.assertEqual(reopened.reconcile_observed(self.broker, client_id), record)
            self.assertEqual(reopened.events(client_id), events)
            result = assess_replacement_chain(reopened, self.broker, self.req.client_order_id)
            self.assertEqual(result.filled_shares, Decimal('1.300000001'))
            self.assertEqual(result.successor_remaining_shares, Decimal('2.699999999'))
            self.assertFalse(result.release_authorized)
            self.assertFalse(result.dispatch_authorized)

    def test_legacy_filled_order_remains_readable_but_cannot_be_backfilled(self):
        self.prepare_chain(filled='1', predecessor_fills=(('FILL-A', '0.4'), ('FILL-B', '0.6')))
        client_id = self.req.client_order_id
        legacy_detail = self.rewrite_last_observation(self.legacy_observation)
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            self.assertEqual(reopened.get(client_id).observed_filled_quantity, Decimal('1'))
            self.assertEqual(reopened.observed_fill_owners(), {'FILL-A': 'SIM-1', 'FILL-B': 'SIM-1'})
            self.assertTrue(all(fill.quantity is None for fill in reopened.observed_fills().values()))
            with self.assertRaisesRegex(IntentIntegrityError, 'Legacy fill quantity is unverified'):
                assess_replacement_chain(reopened, self.broker, client_id)
            with self.assertRaisesRegex(IntentIntegrityError, 'Legacy fill quantity is unverified'):
                reopened.reconcile_observed(self.broker, client_id)
            self.assertEqual(len(reopened.events(client_id)), 2)
            self.assertEqual(reopened.events(client_id)[-1][2], legacy_detail)
            new_request = OrderRequest(reopened.new_client_order_id(), 'SPY', 'buy', Decimal('1'))
            reopened.prepare(new_request)
            self.broker.submit_order(new_request)
            self.broker.fill(new_request.client_order_id, Decimal('0.2'), Decimal('100'))
            fresh_fill_id = self.broker.activities[-1].activity_id
            self.assertEqual(reopened.reconcile_observed(self.broker, new_request.client_order_id)
                             .observed_filled_quantity, Decimal('0.2'))
            self.assertIsNone(reopened.observed_fills()['FILL-A'].quantity)
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            self.assertEqual(reopened.events(client_id)[-1][2], legacy_detail)
            self.assertIsNone(reopened.observed_fills()['FILL-A'].quantity)
            self.assertEqual(reopened.observed_fills()[fresh_fill_id].quantity, Decimal('0.2'))

    def test_legacy_zero_fill_observation_can_be_followed_by_quantity_evidence(self):
        self.prepare_chain()
        client_id = self.req.client_order_id
        legacy_detail = self.rewrite_last_observation(self.legacy_observation)
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            self.assertEqual(assess_replacement_chain(reopened, self.broker, client_id).filled_shares,
                             Decimal('0'))
            reopened.reconcile_observed(self.broker, client_id)
            events = reopened.events(client_id)
            self.assertEqual(events[-2][2], legacy_detail)
            self.assertEqual(json.loads(events[-1][2])['fills'], [])
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            self.assertEqual(reopened.events(client_id), events)
            self.assertEqual(reopened.observed_fills(), {})

    def test_reopen_rejects_downgraded_observation_after_quantity_evidence(self):
        self.prepare_chain(filled='0.1')
        successor_client_id = self.prepare_local_successor('FILL-y')
        self.j.reconcile_observed(self.broker, successor_client_id)
        self.rewrite_last_observation(self.legacy_observation)
        with self.assertRaisesRegex(IntentIntegrityError, 'Legacy observation follows'):
            with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT'):
                self.fail('Journal reopened after a downgrade in observation evidence')

    def test_reopen_refuses_historical_quantity_swap_with_valid_event_hash(self):
        self.prepare_chain()
        client_id = self.prepare_local_successor('FILL-A')
        self.j.reconcile_observed(self.broker, client_id)
        order = self.broker.orders[client_id]
        self.broker.orders[client_id] = replace(order, filled_quantity=Decimal('0.5'))
        self.broker.activities.append(self.activity('FILL-B', order.order_id, '0.3'))
        self.j.reconcile_observed(self.broker, client_id)
        self.rewrite_last_observation(lambda evidence: evidence.update(
            fills=[['FILL-A', '0.3'], ['FILL-B', '0.2']],
        ))
        with self.assertRaisesRegex(IntentIntegrityError, 'fill quantity changed'):
            with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT'):
                self.fail('Journal reopened with conflicting per-fill quantities')

    def test_reopen_requires_per_fill_quantities_to_conserve_observed_total(self):
        self.prepare_chain(filled='1', predecessor_fills=(('FILL-A', '0.4'), ('FILL-B', '0.6')))
        self.rewrite_last_observation(lambda evidence: evidence.update(
            fills=[['FILL-A', '0.4'], ['FILL-B', '0.600000001']],
        ))
        with self.assertRaisesRegex(IntentIntegrityError, 'disagree with filled quantity'):
            with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT'):
                self.fail('Journal reopened with a nonconserving quantity total')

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

    def test_journal_refuses_mis_scoped_or_non_decimal_activities_without_writing(self):
        self.prepare_chain()
        client_id = self.prepare_local_successor('FILL-y')
        activity = self.broker.activities[0]
        events = self.j.events(client_id)
        record = self.j.get(client_id)
        for invalid in ((activity, replace(activity, activity_id='FILL-other', order_id='SIM-1')),
                        (replace(activity, quantity=0.2),)):
            with self.subTest(invalid=invalid):
                self.broker.get_activities = lambda *, order_id: invalid
                with self.assertRaisesRegex(IntentIntegrityError, 'not conclusively verified'):
                    self.j.reconcile_observed(self.broker, client_id)
                self.assertEqual(self.j.events(client_id), events)
                self.assertEqual(self.j.get(client_id), record)

    def test_restart_refuses_historical_conflict_with_valid_event_hash(self):
        self.prepare_chain(filled='0.1')
        client_id = self.prepare_local_successor('FILL-y')
        self.j.reconcile_observed(self.broker, client_id)
        self.rewrite_last_observation(lambda evidence: evidence.update(fills=[['FILL-x', '0.2']]))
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
