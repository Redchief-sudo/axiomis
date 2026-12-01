"""Rev.5.2.2.1 regression tests of actual journal and exposure reporting code."""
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

from broker.port import Account, OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.exposure import assess_exposure
from order_control.journal import IntentIntegrityError, IntentJournal, _digest


class ExposureIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'journal.sqlite'
        self.broker = SimulatedBroker(cash=Decimal('10000'))
        self.broker.set_quote(Quote('SPY', Decimal('99'), Decimal('101'), '2026-01-05T15:00:00Z'))

    def journal(self):
        return IntentJournal(self.db, venue='simulated', account_id='SIM-ACCOUNT')

    def prepare(self, j, side='buy'):
        req = OrderRequest(j.new_client_order_id(), 'SPY', side, Decimal('5'))
        j.prepare(req)
        return req

    def test_replaced_successor_cannot_report_five_shares_as_cap(self):
        with self.journal() as j:
            req = self.prepare(j)
            self.broker.submit_order(req)
            self.broker.orders[req.client_order_id] = replace(
                self.broker.orders[req.client_order_id], status='replaced',
                replaced_by_order_id='SIM-NEW-50')
            j.reconcile_observed(self.broker, req.client_order_id)
            result = assess_exposure(j, self.broker)
            self.assertEqual(result.journal_potential_buy_shares, ())
            self.assertEqual(result.unbounded_replacement_symbols, ('SPY',))
            self.assertEqual(result.replacement_client_ids, (req.client_order_id,))
            self.assertTrue(result.market_buy_cash_requirement_unbounded)
            self.assertFalse(result.dispatch_authorized)

    def test_pending_replace_even_after_partial_fill_remains_unbounded(self):
        with self.journal() as j:
            req = self.prepare(j)
            self.broker.submit_order(req)
            self.broker.fill(req.client_order_id, Decimal('2'), Decimal('100'))
            self.broker.orders[req.client_order_id] = replace(
                self.broker.orders[req.client_order_id], status='pending_replace')
            j.reconcile_observed(self.broker, req.client_order_id)
            result = assess_exposure(j, self.broker)
            self.assertEqual(result.broker_positions, (('SPY', Decimal('2')),))
            self.assertEqual(result.unbounded_replacement_symbols, ('SPY',))
            self.assertEqual(result.journal_potential_buy_shares, ())
            self.assertIn(req.client_order_id, result.uncertain_client_ids)

    def test_replacement_in_one_symbol_does_not_mask_other_symbols(self):
        with self.journal() as j:
            req = self.prepare(j)
            self.broker.submit_order(req)
            self.broker.orders[req.client_order_id] = replace(
                self.broker.orders[req.client_order_id], status='pending_replace')
            j.reconcile_observed(self.broker, req.client_order_id)
            self.assertEqual(assess_exposure(j, self.broker).unbounded_replacement_symbols, ('SPY',))

    def test_negative_cash_is_reported_without_claiming_positive_capacity(self):
        real_get = self.broker.get_account
        def margin_account():
            return replace(real_get(), cash=Decimal('-1250.00'),
                           buying_power=Decimal('3500.25'))
        self.broker.get_account = margin_account
        with self.journal() as j:
            result = assess_exposure(j, self.broker)
            self.assertEqual(result.broker_cash, Decimal('-1250.00'))
            self.assertTrue(result.broker_cash_negative)
            self.assertEqual(result.broker_buying_power, Decimal('3500.25'))
            self.assertFalse(result.dispatch_authorized)

    def test_nonfinite_cash_and_negative_buying_power_refused(self):
        real_get = self.broker.get_account
        with self.journal() as j:
            for cash, buying_power in [(Decimal('NaN'), Decimal('10')),
                                       (Decimal('Infinity'), Decimal('10')),
                                       (Decimal('0'), Decimal('-1'))]:
                self.broker.get_account = (lambda c=cash, b=buying_power:
                                           replace(real_get(), cash=c, buying_power=b))
                with self.assertRaises(IntentIntegrityError):
                    assess_exposure(j, self.broker)

    def test_prepared_intent_is_explicitly_disclosed(self):
        with self.journal() as j:
            req = self.prepare(j)
            report = assess_exposure(j, self.broker)
            self.assertEqual(report.prepared_client_ids, (req.client_order_id,))
            self.assertEqual(report.journal_potential_buy_shares, (('SPY', Decimal('5')),))

    def test_forged_valid_hash_review_on_filled_intent_refused_on_reopen(self):
        with self.journal() as j:
            req = self.prepare(j)
            self.broker.submit_order(req)
            self.broker.fill(req.client_order_id, Decimal('5'), Decimal('100'))
            j.reconcile_observed(self.broker, req.client_order_id)
            with self.assertRaises(IntentIntegrityError):
                j.record_operator_review(req.client_order_id, operator='reviewer',
                    evidence_reference='case', finding='MANUAL_INVESTIGATION_OPEN')
        con = sqlite3.connect(self.db)
        rev, head = con.execute('SELECT revision,event_hash FROM events ORDER BY revision DESC LIMIT 1').fetchone()
        payload = json.dumps({'intent': req.client_order_id, 'operator': 'reviewer',
                              'reference': 'case', 'finding': 'MANUAL_INVESTIGATION_OPEN'},
                             sort_keys=True, separators=(',', ':'))
        con.execute('INSERT INTO events VALUES (?,?,?,?,?,?)',
                    (rev + 1, None, 'OPERATOR_REVIEW', payload, head,
                     _digest(head, rev + 1, None, 'OPERATOR_REVIEW', payload)))
        con.commit()
        con.close()
        with self.assertRaisesRegex(IntentIntegrityError, 'operator review|Operator review'):
            self.journal()

    def test_review_reopens_when_intent_was_uncertain_at_event_time(self):
        with self.journal() as j:
            req = self.prepare(j)
            j.mark_external_outcome_unknown(req.client_order_id, evidence_reference='timeout')
            j.record_operator_review(req.client_order_id, operator='reviewer',
                evidence_reference='case', finding='MANUAL_INVESTIGATION_OPEN')
        with self.journal() as j:
            self.assertEqual(j.get(req.client_order_id).status, 'OUTCOME_UNKNOWN')
            self.assertEqual(len([e for e in j.journal_events() if e[1] == 'OPERATOR_REVIEW']), 1)


if __name__ == '__main__':
    unittest.main()
