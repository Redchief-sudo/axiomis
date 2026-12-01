"""Rev.5.2.2.3 evidence-only replacement-chain tests."""
from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from broker.port import Activity, Order, OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.journal import IntentIntegrityError, IntentJournal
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
        req = OrderRequest(self.j.new_client_order_id(), 'SPY', 'buy', Decimal('5'))
        self.j.prepare(req)
        self.req = req
        self.broker.submit_order(req)
        self.broker.orders[req.client_order_id] = replace(
            self.broker.orders[req.client_order_id], status='replaced',
            replaced_by_order_id='SIM-SECOND')
        self.j.reconcile_observed(self.broker, req.client_order_id)
        self.add_successor()

    def add_successor(self, *, qty='50', status='new', filled='0', replaced_by=None, order_id='SIM-SECOND'):
        self.broker.orders['successor'] = Order(order_id, 'successor', 'SPY', 'buy',
            Decimal(qty), Decimal(filled), status, None, replaced_by, 'market', 'day')

    def assess(self):
        return assess_replacement_chain(self.j, self.broker, self.req.client_order_id)

    def test_larger_successor_does_not_release_or_reduce_reservation(self):
        result = self.assess()
        self.assertEqual(result.successor_quantity, Decimal('50'))
        self.assertEqual(result.successor_remaining_shares, Decimal('50'))
        self.assertEqual(result.order_ids, ('SIM-1', 'SIM-SECOND'))
        self.assertFalse(result.release_authorized)
        self.assertFalse(result.dispatch_authorized)
        self.assertEqual(self.j.get(self.req.client_order_id).status, 'REPLACED_REVIEW_REQUIRED')

    def test_predecessor_and_successor_fills_count_once(self):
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
        del self.broker.orders['successor']
        with self.assertRaisesRegex(IntentIntegrityError, 'not visible'):
            self.assess()

    def test_wrong_symbol_and_side_refused(self):
        original = self.broker.orders['successor']
        for changes in ({'symbol': 'QQQ'}, {'side': 'sell'}):
            with self.subTest(changes=changes):
                self.broker.orders['successor'] = replace(original, **changes)
                with self.assertRaisesRegex(IntentIntegrityError, 'symbol or side'):
                    self.assess()
        self.broker.orders['successor'] = original

    def test_duplicate_activity_across_chain_refused(self):
        self.broker.activities.append(Activity('duplicate', 'SIM-1', 'SPY', 'buy', Decimal('1'), Decimal('100'), '2026-01-05T15:01:00Z'))
        self.broker.activities.append(Activity('duplicate', 'SIM-SECOND', 'SPY', 'buy', Decimal('1'), Decimal('100'), '2026-01-05T15:02:00Z'))
        self.broker.orders[self.req.client_order_id] = replace(self.broker.orders[self.req.client_order_id], filled_quantity=Decimal('1'))
        self.broker.orders['successor'] = replace(self.broker.orders['successor'], status='partially_filled', filled_quantity=Decimal('1'))
        with self.assertRaisesRegex(IntentIntegrityError, 'duplicated'):
            self.assess()

    def test_broker_outage_refuses_without_journal_change(self):
        initial = self.j.get(self.req.client_order_id)
        self.broker.unavailable = True
        with self.assertRaisesRegex(IntentIntegrityError, 'unavailable'):
            self.assess()
        self.assertEqual(self.j.get(self.req.client_order_id), initial)

    def test_snapshot_mutation_refuses(self):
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
        self.add_successor(status='replaced', replaced_by='SIM-1')
        with self.assertRaisesRegex(IntentIntegrityError, 'cycle'):
            self.assess()

    def test_restart_preserves_unresolved_status(self):
        self.assertEqual(self.assess().successor_quantity, Decimal('50'))
        self.j.close()
        with IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT') as reopened:
            self.assertEqual(reopened.get(self.req.client_order_id).status, 'REPLACED_REVIEW_REQUIRED')
            self.assertFalse(assess_replacement_chain(reopened, self.broker,
                         self.req.client_order_id).release_authorized)


if __name__ == '__main__':
    unittest.main()
