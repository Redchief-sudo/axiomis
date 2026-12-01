"""Rev.5.1.1 adversarial checks. All brokers are explicitly simulated."""
from __future__ import annotations

import os
import subprocess
import sqlite3
import sys
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.port import OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.journal import IntentBusy, IntentIntegrityError, IntentJournal


class IntegrityHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'j.sqlite'
        self.broker = SimulatedBroker()
        self.broker.set_quote(Quote('SPY', D('100'), D('101'), '2026-01-05T15:00:00Z'))

    def journal(self, path=None):
        return IntentJournal(path or self.path, venue='simulated', account_id='SIM-ACCOUNT')

    def prepared(self, j):
        client = j.new_client_order_id()
        req = OrderRequest(client, 'SPY', 'buy', D('2'))
        j.prepare(req)
        self.broker.submit_order(req)
        return client

    def test_journal_identity_persistent_and_foreign_order_refused(self):
        with self.journal() as j:
            jid = j.journal_id
            old = j.new_client_order_id()
            j.prepare(OrderRequest(old, 'SPY', 'buy', D('2')))
        with self.journal() as j:
            self.assertEqual(j.journal_id, jid)
            self.assertEqual(j.get(old).status, 'PREPARED')
            foreign = 'ax' + '9' * 24 + '-' + 'b' * 16
            with self.assertRaises(IntentIntegrityError):
                j.prepare(OrderRequest(foreign, 'SPY', 'buy', D('2')))
            with self.assertRaises(IntentIntegrityError):
                j.reconcile_observed(self.broker, foreign)
        with self.journal(Path(self.tmp.name) / 'other.sqlite') as other:
            self.assertNotEqual(other.journal_id, jid)
            with self.assertRaises(IntentIntegrityError):
                other.prepare(OrderRequest(old, 'SPY', 'buy', D('2')))

    def test_pending_cancel_and_done_for_day_capture_partial_fills(self):
        with self.journal() as j:
            client = self.prepared(j)
            self.broker.fill(client, D('1'), D('101'))
            for status, expected in [('pending_cancel', 'PENDING_CANCEL'),
                                     ('done_for_day', 'DONE_FOR_DAY'),
                                     ('pending_replace', 'PENDING_REPLACE')]:
                self.broker.orders[client] = replace(self.broker.orders[client], status=status)
                observed = j.reconcile_observed(self.broker, client)
                self.assertEqual(observed.status, expected)
                self.assertEqual(observed.observed_filled_quantity, D('1'))
        with self.journal() as j:
            self.assertEqual(j.get(client).observed_filled_quantity, D('1'))

    def test_all_additional_statuses_with_explicit_interpretation(self):
        for status in ('accepted_for_bidding', 'held', 'stopped', 'suspended', 'calculated'):
            with self.subTest(status=status):
                with self.journal(Path(self.tmp.name) / (status + '.db')) as j:
                    client = j.new_client_order_id()
                    req = OrderRequest(client,'SPY','buy',D('2'))
                    j.prepare(req)
                    self.broker.submit_order(req)
                    self.broker.orders[client] = replace(self.broker.orders[client], status=status)
                    self.assertEqual(j.reconcile_observed(self.broker,client).observed_filled_quantity,D('0'))

    def test_replaced_without_link_refused_and_with_link_persists(self):
        with self.journal() as j:
            client = self.prepared(j)
            orig = self.broker.orders[client]
            self.broker.orders[client] = replace(orig, status='replaced')
            with self.assertRaises(IntentIntegrityError):
                j.reconcile_observed(self.broker,client)
            self.assertEqual(j.get(client).status, 'PREPARED')
            self.broker.orders[client] = replace(orig,status='replaced',replaced_by_order_id='SIM-successor-7')
            record = j.reconcile_observed(self.broker,client)
            self.assertEqual(record.status, 'REPLACED_REVIEW_REQUIRED')
            self.assertEqual(record.replaced_by_order_id, 'SIM-successor-7')
        with self.journal() as j:
            self.assertEqual(j.get(client), record)

    def test_reconcile_rejects_broker_state_inconsistent_on_reopen(self):
        with self.journal() as j:
            client=self.prepared(j)
            self.broker.orders[client] = replace(self.broker.orders[client],status='filled')
            with self.assertRaises(IntentIntegrityError): j.reconcile_observed(self.broker,client)
            self.assertEqual(j.get(client).status,'PREPARED')

    def test_symbol_quantity_and_duration_rejected(self):
        with self.journal() as j:
            for symbol in ('spy', 'SP Y', 'BRK/B', 'SPY;--'):
                with self.subTest(symbol=symbol), self.assertRaises(IntentIntegrityError):
                    j.prepare(OrderRequest(j.new_client_order_id(),symbol,'buy',D('1')))
            for qty in ('1e-30', '0.0000000001'):
                with self.subTest(qty=qty), self.assertRaises(IntentIntegrityError):
                    j.prepare(OrderRequest(j.new_client_order_id(),'SPY','buy',D(qty)))
            with self.assertRaises(IntentIntegrityError):
                j.prepare(OrderRequest(j.new_client_order_id(),'SPY','buy',D('1'), time_in_force='gtc'))

    def test_symlink_alias_cannot_acquire_second_owner(self):
        alias = Path(self.tmp.name) / 'alias.db'
        with self.journal() as j:
            alias.symlink_to(self.path)
            with self.assertRaises(IntentBusy): self.journal(alias)
            self.assertEqual(j.path, alias.resolve())
        with self.journal(alias) as reopened:
            self.assertEqual(reopened.path, self.path)

    def test_hard_link_alias_refused(self):
        with self.journal(): pass
        alias = Path(self.tmp.name) / 'hard.db'
        os.link(self.path, alias)
        with self.assertRaises(IntentIntegrityError): self.journal(alias)
        with self.assertRaises(IntentIntegrityError): self.journal()

    def test_old_schema_refused_without_modification(self):
        with self.journal() as j: pass
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE journal_meta SET schema_version=1')
        db.close()
        with self.assertRaises(IntentIntegrityError): self.journal()

    def test_independent_process_cannot_open_alias(self):
        alias = Path(self.tmp.name) / 'subprocess-alias.db'
        with self.journal() as j:
            alias.symlink_to(self.path)
            script = ("import sys; from order_control.journal import IntentJournal,IntentBusy; "
                      "IntentJournal(sys.argv[1],venue='simulated',account_id='SIM-ACCOUNT')")
            outcome = subprocess.run([sys.executable, '-c', script, str(alias)],
                                     cwd=str(Path(__file__).resolve().parents[1]),
                                     capture_output=True, text=True, timeout=10)
            self.assertNotEqual(outcome.returncode, 0)
            self.assertIn('IntentBusy', outcome.stderr)

    def test_order_terms_are_verified(self):
        with self.journal() as j:
            client = self.prepared(j)
            order = self.broker.orders[client]
            for kwargs in ({'order_type':'limit'}, {'time_in_force':'gtc'},
                           {'order_type':None}):
                with self.subTest(kwargs=kwargs):
                    self.broker.orders[client] = replace(order,**kwargs)
                    with self.assertRaises(IntentIntegrityError):
                        j.reconcile_observed(self.broker, client)
                    self.assertEqual(j.get(client).status,'PREPARED')

    def test_fill_ids_never_disappear_when_reobserved(self):
        with self.journal() as j:
            client = self.prepared(j)
            self.broker.fill(client,D('1'),D('101'))
            record = j.reconcile_observed(self.broker,client)
            self.assertEqual(record.observed_filled_quantity,D('1'))
            old_activities = list(self.broker.activities)
            # Replace an activity with a different ID, same totals. That is not
            # proof the old fill never occurred and cannot overwrite its evidence.
            self.broker.activities[0] = replace(old_activities[0],activity_id='SIM-OTHER')
            with self.assertRaises(IntentIntegrityError):
                j.reconcile_observed(self.broker,client)
            self.assertEqual(j.get(client),record)

    def test_broker_reconciliation_remains_read_only(self):
        with self.journal() as j:
            self.prepared(j)
            self.assertFalse(hasattr(j, 'submit_order'))
            self.assertFalse(hasattr(j, 'cancel_order'))

if __name__ == '__main__': unittest.main()
