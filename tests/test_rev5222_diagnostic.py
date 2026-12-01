"""Rev.5.2.2.2: mixed-side obligations cannot disappear behind a replacement."""
from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.port import OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.exposure import assess_exposure
from order_control.journal import IntentJournal


class MixedReplacementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'journal.sqlite'
        self.broker = SimulatedBroker(cash=Decimal('10000'))
        for symbol in ('SPY', 'QQQ'):
            self.broker.set_quote(Quote(symbol, Decimal('99'), Decimal('101'), '2026-01-05T15:00:00Z'))
        self.broker.positions['SPY'] = (Decimal('20'), Decimal('100'))

    def journal(self):
        return IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT')

    def prepare(self, journal, symbol='SPY', side='buy', quantity='5'):
        req = OrderRequest(journal.new_client_order_id(), symbol, side, Decimal(quantity))
        journal.prepare(req)
        return req

    def replacement(self, journal, side='sell', status='pending_replace'):
        req = self.prepare(journal, side=side, quantity='4')
        self.broker.submit_order(req)
        self.broker.orders[req.client_order_id] = replace(
            self.broker.orders[req.client_order_id], status=status,
            replaced_by_order_id='SIM-NEW' if status == 'replaced' else None)
        journal.reconcile_observed(self.broker, req.client_order_id)
        return req

    def test_sell_replacement_alone_not_buy_cash_flag(self):
        with self.journal() as j:
            self.replacement(j)
            report = assess_exposure(j, self.broker)
            self.assertFalse(report.market_buy_cash_requirement_unbounded)
            self.assertEqual(report.unbounded_symbols_with_buys, ())
            self.assertEqual(report.unbounded_replacement_symbols, ('SPY',))

    def test_sell_replacement_and_prepared_buy_same_symbol(self):
        with self.journal() as j:
            self.replacement(j)
            buy = self.prepare(j, quantity='10')
            report = assess_exposure(j, self.broker)
            self.assertTrue(report.market_buy_cash_requirement_unbounded)
            self.assertEqual(report.unbounded_symbols_with_buys, ('SPY',))
            self.assertEqual(report.journal_potential_buy_shares, ())
            self.assertIn(buy.client_order_id, report.prepared_client_ids)
            self.assertFalse(report.dispatch_authorized)
        with self.journal() as j:
            self.assertEqual(assess_exposure(j, self.broker), report)

    def test_sell_replacement_and_prepared_buy_other_symbol(self):
        with self.journal() as j:
            self.replacement(j)
            self.prepare(j, symbol='QQQ', quantity='1')
            report = assess_exposure(j, self.broker)
            self.assertTrue(report.market_buy_cash_requirement_unbounded)
            self.assertEqual(report.unbounded_symbols_with_buys, ())
            self.assertEqual(report.journal_potential_buy_shares, (('QQQ', Decimal('1')),))

    def test_replaced_sell_and_buy_same_symbol(self):
        with self.journal() as j:
            self.replacement(j, status='replaced')
            self.prepare(j, quantity='10')
            report = assess_exposure(j, self.broker)
            self.assertTrue(report.market_buy_cash_requirement_unbounded)
            self.assertEqual(report.unbounded_symbols_with_buys, ('SPY',))

    def test_buy_replacement_has_unbounded_buy_obligation(self):
        with self.journal() as j:
            self.replacement(j, side='buy')
            report = assess_exposure(j, self.broker)
            self.assertTrue(report.market_buy_cash_requirement_unbounded)
            self.assertEqual(report.unbounded_symbols_with_buys, ('SPY',))
            self.assertEqual(report.journal_potential_buy_shares, ())

    def test_pending_buy_with_full_predecessor_fill_still_unknown_successor(self):
        with self.journal() as j:
            req = self.prepare(j, side='buy', quantity='4')
            self.broker.submit_order(req)
            self.broker.fill(req.client_order_id, Decimal('4'), Decimal('100'))
            self.broker.orders[req.client_order_id] = replace(
                self.broker.orders[req.client_order_id], status='pending_replace')
            j.reconcile_observed(self.broker, req.client_order_id)
            report = assess_exposure(j, self.broker)
            self.assertTrue(report.market_buy_cash_requirement_unbounded)
            self.assertEqual(report.unbounded_symbols_with_buys, ('SPY',))
            self.assertFalse(report.dispatch_authorized)


if __name__ == '__main__':
    unittest.main()
