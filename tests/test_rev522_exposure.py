"""Rev.5.2.2 read-only exposure and operator-evidence regressions."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from broker.port import OrderRequest, Quote, BrokerUnavailable
from broker.simulated import SimulatedBroker
from order_control.exposure import assess_exposure
from order_control.journal import IntentIntegrityError, IntentJournal


class ExposureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'journal.sqlite'
        self.broker = SimulatedBroker(cash=Decimal('10000'))
        self.broker.set_quote(Quote('SPY', Decimal('99'), Decimal('101'),
                                    '2026-01-05T15:00:00Z'))

    def journal(self):
        return IntentJournal(self.path, venue='simulated', account_id='SIM-ACCOUNT')

    def prepare(self, journal, qty='5', side='buy'):
        req = OrderRequest(journal.new_client_order_id(), 'SPY', side, Decimal(qty))
        journal.prepare(req)
        return req

    def test_empty_journal_reports_real_broker_cash_without_trade_authorization(self):
        with self.journal() as j:
            report = assess_exposure(j, self.broker)
            self.assertEqual(report.broker_cash, Decimal('10000'))
            self.assertEqual(report.journal_potential_buy_shares, ())
            self.assertFalse(report.market_buy_cash_requirement_unbounded)
            self.assertFalse(report.dispatch_authorized)
            self.assertTrue(report.account_wide_open_order_coverage_unverified)

    def test_unknown_not_found_retains_full_obligation_after_checkpoint(self):
        with self.journal() as j:
            req = self.prepare(j)
            j.mark_external_outcome_unknown(req.client_order_id, evidence_reference='timeout')
            j.catch_up_continuity(self.broker)
            report = assess_exposure(j, self.broker)
            self.assertEqual(report.journal_potential_buy_shares, (('SPY', Decimal('5')),))
            self.assertTrue(report.market_buy_cash_requirement_unbounded)
            self.assertEqual(report.uncertain_client_ids, (req.client_order_id,))
            self.assertFalse(report.dispatch_authorized)

    def test_partial_fill_not_double_counted_as_pending_shares(self):
        with self.journal() as j:
            req = self.prepare(j)
            self.broker.submit_order(req)
            self.broker.fill(req.client_order_id, Decimal('2'), Decimal('100'))
            j.reconcile_observed(self.broker, req.client_order_id)
            report = assess_exposure(j, self.broker)
            self.assertEqual(report.broker_positions, (('SPY', Decimal('2')),))
            self.assertEqual(report.journal_potential_buy_shares, (('SPY', Decimal('3')),))
            self.assertEqual(report.broker_cash, Decimal('9800'))

    def test_unknown_after_observed_partial_retains_original_maximum(self):
        with self.journal() as j:
            req = self.prepare(j)
            j.mark_external_outcome_unknown(req.client_order_id, evidence_reference='timeout')
            self.broker.submit_order(req)
            self.broker.fill(req.client_order_id, Decimal('2'), Decimal('100'))
            report = assess_exposure(j, self.broker)
            self.assertEqual(report.broker_positions, (('SPY', Decimal('2')),))
            self.assertEqual(report.journal_potential_buy_shares, (('SPY', Decimal('5')),))
            self.assertFalse(report.dispatch_authorized)

    def test_two_pending_orders_aggregate_exact_shares(self):
        with self.journal() as j:
            self.prepare(j, '0.123456789')
            self.prepare(j, '0.2')
            report = assess_exposure(j, self.broker)
            self.assertEqual(report.journal_potential_buy_shares, (('SPY', Decimal('0.323456789')),))

    def test_broker_outage_blocks_exposure_report(self):
        with self.journal() as j:
            self.broker.unavailable = True
            with self.assertRaises(IntentIntegrityError):
                assess_exposure(j, self.broker)

    def test_operator_review_is_durable_but_does_not_release_uncertainty(self):
        with self.journal() as j:
            req = self.prepare(j)
            j.mark_external_outcome_unknown(req.client_order_id, evidence_reference='timeout')
            before = j.get(req.client_order_id)
            rev = j.record_operator_review(req.client_order_id, operator='reviewer',
                        evidence_reference='support-case-123', finding='BROKER_EVIDENCE_INCOMPLETE')
            self.assertEqual(len(j.journal_events()), 1)
            self.assertEqual(j.get(req.client_order_id), before)
            self.assertEqual(j.journal_events()[0][0], rev)
        with self.journal() as j:
            self.assertEqual(j.get(req.client_order_id).status, 'OUTCOME_UNKNOWN')
            self.assertEqual(assess_exposure(j, self.broker).journal_potential_buy_shares,
                             (('SPY', Decimal('5')),))

    def test_operator_review_rejects_invalid_evidence_and_nonuncertain_order(self):
        with self.journal() as j:
            req = self.prepare(j)
            with self.assertRaises(IntentIntegrityError):
                j.record_operator_review(req.client_order_id, operator='person',
                                         evidence_reference='case', finding='MANUAL_INVESTIGATION_OPEN')
            j.mark_external_outcome_unknown(req.client_order_id, evidence_reference='timeout')
            with self.assertRaises(IntentIntegrityError):
                j.record_operator_review(req.client_order_id, operator='',
                                         evidence_reference='case', finding='MANUAL_INVESTIGATION_OPEN')
            with self.assertRaises(IntentIntegrityError):
                j.record_operator_review(req.client_order_id, operator='person',
                                         evidence_reference='case', finding='RESOLVED')
            self.assertFalse(j.journal_events())

    def test_operator_review_transaction_rolls_back_on_event_failure(self):
        with self.journal() as j:
            req = self.prepare(j)
            j.mark_external_outcome_unknown(req.client_order_id, evidence_reference='timeout')
            original = j._event
            def fail(client_id, action, detail):
                if action == 'OPERATOR_REVIEW':
                    raise RuntimeError('injected interruption')
                return original(client_id, action, detail)
            j._event = fail
            with self.assertRaisesRegex(RuntimeError, 'interruption'):
                j.record_operator_review(req.client_order_id, operator='person',
                    evidence_reference='support-42', finding='BROKER_EVIDENCE_INCOMPLETE')
            self.assertEqual(j.journal_events(), ())
        with self.journal() as j:
            self.assertEqual(j.get(req.client_order_id).status, 'OUTCOME_UNKNOWN')
            self.assertEqual(j.journal_events(), ())

    def test_unknown_sell_commitment_is_not_subtracted_from_broker_position(self):
        self.broker.positions['SPY'] = (Decimal('9'), Decimal('100'))
        with self.journal() as j:
            req = self.prepare(j, qty='4', side='sell')
            j.mark_external_outcome_unknown(req.client_order_id, evidence_reference='timeout')
            report = assess_exposure(j, self.broker)
            self.assertEqual(report.broker_positions, (('SPY', Decimal('9')),))
            self.assertEqual(report.journal_potential_sell_shares, (('SPY', Decimal('4')),))
            self.assertFalse(report.dispatch_authorized)

    def test_tampered_operator_event_refused_on_reopen(self):
        with self.journal() as j:
            req = self.prepare(j)
            j.mark_external_outcome_unknown(req.client_order_id, evidence_reference='timeout')
            j.record_operator_review(req.client_order_id, operator='person',
                                     evidence_reference='case', finding='MANUAL_INVESTIGATION_OPEN')
        con = sqlite3.connect(self.path)
        con.execute("UPDATE events SET detail='{}' WHERE action='OPERATOR_REVIEW'")
        con.commit(); con.close()
        with self.assertRaises(IntentIntegrityError):
            self.journal()

    def test_replacement_remains_unresolved_even_with_successor_id(self):
        with self.journal() as j:
            req = self.prepare(j)
            self.broker.submit_order(req)
            self.broker.orders[req.client_order_id] = replace(
                self.broker.orders[req.client_order_id], status='replaced',
                replaced_by_order_id='SIM-SUCCESSOR')
            j.reconcile_observed(self.broker, req.client_order_id)
            report = assess_exposure(j, self.broker)
            self.assertEqual(report.replacement_client_ids, (req.client_order_id,))
            self.assertEqual(report.journal_potential_buy_shares, ())
            self.assertEqual(report.unbounded_replacement_symbols, ('SPY',))
            self.assertTrue(report.market_buy_cash_requirement_unbounded)
            self.assertFalse(report.dispatch_authorized)


if __name__ == '__main__':
    unittest.main()
