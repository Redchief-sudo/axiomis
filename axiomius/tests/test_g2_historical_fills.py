"""Historical continuity fixtures. All broker observations are scripted or simulated."""
from dataclasses import replace
import json
import sqlite3
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.port import Activity, BrokerNotFound, BrokerUnavailable, OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.journal import IntentIntegrityError, IntentJournal, _digest


class HistoricalActivityPagingTests(unittest.TestCase):
    def test_short_nonempty_pages_are_followed_until_an_empty_page(self):
        def row(activity_id):
            return {'id': activity_id, 'order_id': 'ORDER', 'symbol': 'SPY',
                    'side': 'buy', 'qty': '0.25', 'price': '100',
                    'transaction_time': '2026-01-05T15:00:00Z'}

        pages = {None: [row('FILL-1')], 'FILL-1': [row('FILL-2')], 'FILL-2': []}
        calls = []

        def transport(url):
            query = parse_qs(urlsplit(url).query)
            token = query.get('page_token', [None])[0]
            calls.append(token)
            return pages[token]

        broker = AlpacaPaperReadOnly('fixture', 'fixture', transport=transport)
        self.assertEqual(tuple(fill.activity_id for fill in broker.get_activities()), ('FILL-1', 'FILL-2'))
        self.assertEqual(calls, [None, 'FILL-1', 'FILL-2'])


    def test_nonempty_last_allowed_page_fails_closed(self):
        calls = []

        def transport(url):
            calls.append(url)
            return [{'id': f'FILL-{len(calls)}', 'order_id': 'ORDER', 'symbol': 'SPY',
                     'side': 'buy', 'qty': '1', 'price': '100',
                     'transaction_time': '2026-01-05T15:00:00Z'}]

        broker = AlpacaPaperReadOnly('fixture', 'fixture', transport=transport)
        with self.assertRaisesRegex(BrokerUnavailable, 'page safety limit'):
            broker.get_activities(max_pages=2)
        self.assertEqual(len(calls), 2)


class HistoricalFillContinuityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'journal.sqlite'
        self.broker = SimulatedBroker()
        self.broker.set_quote(Quote('SPY', Decimal('99'), Decimal('101'), '2026-01-05T15:00:00Z'))

    def journal(self):
        return IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT')

    def record_order(self, journal, *, canceled=False, fill=True):
        request = OrderRequest(journal.new_client_order_id(), 'SPY', 'buy', Decimal('2'))
        journal.prepare(request)
        order = self.broker.submit_order(request)
        if fill:
            self.broker.fill(request.client_order_id, Decimal('1' if canceled else '2'), Decimal('100'))
        if canceled:
            self.broker.cancel_order(order.order_id)
        journal.reconcile_observed(self.broker, request.client_order_id)
        return request.client_order_id

    def snapshot(self, journal):
        intents = journal.list_intents()
        return (journal.scan_checkpoint, journal.journal_events(), intents,
                tuple(journal.events(intent.client_order_id) for intent in intents),
                journal.observed_fills())

    def assert_checkpoint_refused(self, journal):
        before = self.snapshot(journal)
        with self.assertRaises(IntentIntegrityError):
            journal.catch_up_continuity(self.broker)
        self.assertEqual(self.snapshot(journal), before)

    def test_terminal_order_outside_history_requires_direct_evidence_after_restart(self):
        with self.journal() as journal:
            client_id = self.record_order(journal)
            order_id = journal.get(client_id).broker_order_id
            self.assertEqual(journal.catch_up_continuity(self.broker).status, 'ADVANCED')
            before = self.snapshot(journal)

        with self.journal() as reopened, patch.object(self.broker, 'get_order_history_window', return_value=()):
            self.assertEqual(self.snapshot(reopened), before)
            with patch.object(self.broker, 'get_order_by_id', side_effect=BrokerNotFound('outside retention')):
                self.assert_checkpoint_refused(reopened)
            with patch.object(self.broker, 'get_order_by_id', wraps=self.broker.get_order_by_id) as by_id:
                report = reopened.catch_up_continuity(self.broker)
                by_id.assert_called_once_with(order_id)
            self.assertFalse(report.dispatch_authorized)
            self.assertEqual(reopened.get(client_id).status, 'FILLED')

    def test_late_activity_for_old_terminal_order_blocks_checkpoint_without_rewriting(self):
        with self.journal() as journal:
            client_id = self.record_order(journal, canceled=True)
            journal.catch_up_continuity(self.broker)
            terminal = journal.get(client_id)
        self.broker.activities.append(Activity('LATE', terminal.broker_order_id, 'SPY', 'buy',
                                               Decimal('0.001'), Decimal('100'), '2026-01-05T15:01:00Z'))

        with self.journal() as reopened, patch.object(self.broker, 'get_order_history_window', return_value=()):
            self.assert_checkpoint_refused(reopened)
            self.assertEqual(reopened.get(client_id), terminal)
            self.assertNotIn('LATE', reopened.observed_fills())

    def test_delayed_open_order_fill_requires_explicit_attribution_before_checkpoint(self):
        with self.journal() as journal:
            client_id = self.record_order(journal, fill=False)
        self.broker.fill(client_id, Decimal('0.125'), Decimal('100'))
        fill, = self.broker.activities
        self.broker.activities.clear()

        with self.journal() as reopened:
            self.assert_checkpoint_refused(reopened)
            self.broker.activities.append(fill)
            self.assert_checkpoint_refused(reopened)
            observed = reopened.reconcile_observed(self.broker, client_id)
            report = reopened.catch_up_continuity(self.broker)
            self.assertIn(client_id, report.unresolved_intents)
            self.assertFalse(report.dispatch_authorized)
            self.assertEqual(observed.observed_filled_quantity, Decimal('0.125'))
        with self.journal() as reopened:
            self.assertEqual(reopened.observed_fill_owners(), {fill.activity_id: fill.order_id})
            self.assertEqual(reopened.observed_fills()[fill.activity_id].quantity, Decimal('0.125'))

    def test_missing_or_reassigned_durable_fill_refuses_even_after_reopen(self):
        with self.journal() as journal:
            self.record_order(journal)
            journal.catch_up_continuity(self.broker)
        fill, = self.broker.activities

        with self.journal() as reopened, patch.object(self.broker, 'get_order_history_window', return_value=()):
            for rows in ([], [replace(fill, order_id='OTHER')], [replace(fill, quantity=Decimal('1.9'))],
                         [fill, fill]):
                with self.subTest(rows=rows):
                    self.broker.activities[:] = rows
                    self.assert_checkpoint_refused(reopened)

    def test_unavailable_or_changing_activity_snapshot_prevents_dispatch_checkpoint(self):
        with self.journal() as journal:
            request = OrderRequest(journal.new_client_order_id(), 'SPY', 'buy', Decimal('2'))
            journal.prepare(request)
            before = self.snapshot(journal)
            late_fill = Activity('EXTERNAL-FILL', 'EXTERNAL-ORDER', 'SPY', 'buy', Decimal('1'),
                                 Decimal('100'), '2026-01-05T15:01:00Z')
            for result in (BrokerUnavailable('page failed'), [(), (late_fill,)]):
                with self.subTest(result=result), patch.object(self.broker, 'get_activities', side_effect=result):
                    with self.assertRaises(IntentIntegrityError):
                        journal.mark_dispatch_pending(request.client_order_id, self.broker)
                    self.assertEqual(self.snapshot(journal), before)

    def test_foreign_activity_outside_history_requires_attribution_and_exact_limit(self):
        order_request = OrderRequest('external-ui-order', 'SPY', 'buy', Decimal('2'))
        order = self.broker.submit_order(order_request)
        self.broker.fill(order_request.client_order_id, Decimal('1'), Decimal('100'))
        with self.journal() as journal, patch.object(self.broker, 'get_order_history_window', return_value=()):
            with patch.object(self.broker, 'get_order_by_id', side_effect=BrokerNotFound('outside retention')):
                self.assert_checkpoint_refused(journal)
            with patch.object(self.broker, 'get_order_by_id', wraps=self.broker.get_order_by_id) as direct:
                report = journal.catch_up_continuity(self.broker)
                direct.assert_called_once_with(order.order_id)
            self.assertTrue(report.fill_history_checked)
            self.assertEqual(journal.list_intents(), ())
            self.broker.activities.append(replace(self.broker.activities[0], activity_id='EXCESS',
                                                  quantity=Decimal('0.000000001')))
            self.assert_checkpoint_refused(journal)

    def test_discovered_order_cannot_disappear_from_its_client_lookup(self):
        with self.journal() as journal:
            request = OrderRequest(journal.new_client_order_id(), 'SPY', 'buy', Decimal('2'))
            journal.prepare(request)
            journal.mark_external_outcome_unknown(request.client_order_id, evidence_reference='fixture-timeout')
            self.broker.submit_order(request)
            with patch.object(self.broker, 'get_order_by_client_order_id', return_value=None):
                self.assert_checkpoint_refused(journal)

    def test_owned_successor_activity_is_not_foreign_evidence(self):
        with self.journal() as journal:
            client = self.record_order(journal, fill=False)
            successor = self.broker.submit_order(OrderRequest('successor-external-id', 'SPY', 'buy', Decimal('2')))
            self.broker.orders[client] = replace(self.broker.orders[client], status='replaced',
                                                 replaced_by_order_id=successor.order_id)
            journal.reconcile_observed(self.broker, client)
            self.broker.fill(successor.client_order_id, Decimal('1'), Decimal('100'))
            self.assert_checkpoint_refused(journal)
            self.broker.activities.clear()
            # A missing activity cannot make the known successor fill invisible.
            self.assert_checkpoint_refused(journal)

    def test_legacy_fill_quantities_remain_unverified_after_restart(self):
        with self.journal() as journal:
            client_id = self.record_order(journal)
        connection = sqlite3.connect(self.path)
        try:
            revision, detail, previous = connection.execute(
                "SELECT revision,detail,previous_hash FROM events WHERE action='OBSERVED'").fetchone()
            payload = json.loads(detail)
            payload['fill_ids'] = [fill_id for fill_id, _ in payload.pop('fills')]
            legacy = json.dumps(payload, sort_keys=True, separators=(',', ':'))
            connection.execute('UPDATE events SET detail=?, event_hash=? WHERE revision=?',
                               (legacy, _digest(previous, revision, client_id, 'OBSERVED', legacy), revision))
            connection.commit()
        finally:
            connection.close()
        with self.journal() as reopened:
            fill, = reopened.observed_fills().values()
            self.assertIsNone(fill.quantity)
            self.assert_checkpoint_refused(reopened)
