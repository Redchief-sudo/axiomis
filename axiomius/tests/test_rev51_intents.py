"""Rev.5.1 journal tests: all broker responses are explicitly simulated, not Alpaca evidence."""
import sqlite3
import sys
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from broker.port import Account, BrokerUnavailable, OrderRequest, Quote
from broker.simulated import SimulatedBroker
from order_control.journal import IntentBusy, IntentIntegrityError, IntentJournal


def request(client='ci1', qty='2',side='buy'):
    return OrderRequest(client,'SPY',side,D(qty))


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'intent.sqlite'
        self.broker=SimulatedBroker()
        with self.journal() as _j: self.cid=_j.new_client_order_id()
        self.broker.set_quote(Quote('SPY',D('99'),D('101'),'2026-01-05T15:00:00Z'))

    def req(self, qty='2', side='buy', client=None):
        return request(client or self.cid, qty, side)

    def journal(self):
        return IntentJournal(self.path,venue='simulated',account_id='SIM-ACCOUNT')

    def test_prepare_durable_across_restart_and_canonical_idempotent(self):
        with self.journal() as j:
            first=j.prepare(self.req())
            same=j.prepare(self.req(qty='2.000'))
            self.assertEqual(first,same)
            self.assertEqual(len(j.events(self.cid)),1)
        with self.journal() as j:
            self.assertEqual(j.get(self.cid),first)

    def test_conflicting_id_fails_without_mutating_original(self):
        with self.journal() as j:
            first=j.prepare(self.req())
            with self.assertRaises(IntentIntegrityError): j.prepare(self.req(qty='3'))
            with self.assertRaises(IntentIntegrityError): j.prepare(self.req(side='sell'))
            self.assertEqual(j.get(self.cid),first)

    def test_journal_exclusive_lock(self):
        with self.journal():
            with self.assertRaises(IntentBusy): self.journal()

    def test_account_and_venue_binding(self):
        with self.journal() as j: j.prepare(self.req())
        for venue,account in [('alpaca_paper','SIM-ACCOUNT'),('simulated','OTHER')]:
            with self.subTest(venue=venue,account=account):
                with self.assertRaises(IntentIntegrityError):
                    IntentJournal(self.path,venue=venue,account_id=account)

    def test_prepared_never_triggers_submission(self):
        class ReadOnly:
            venue='simulated'
            def get_account(self): return Account('SIM-ACCOUNT','USD',D('100'),D('100'),D('100'),'ACTIVE')
            def get_order_by_client_order_id(self,*_): raise BrokerUnavailable('No connectivity')
            def submit_order(self,*_): raise AssertionError('Forbidden broker write')
            def cancel_order(self,*_): raise AssertionError('Forbidden broker write')
        with self.journal() as j:
            j.prepare(self.req())
            with self.assertRaises(IntentIntegrityError): j.reconcile_observed(ReadOnly(),self.cid)
            self.assertEqual(j.get(self.cid).status,'PREPARED')

    def test_unknown_outcome_persists_and_does_not_allow_reprepare(self):
        with self.journal() as j:
            j.prepare(self.req())
            j.mark_external_outcome_unknown(self.cid,evidence_reference='operator-ticket-7')
        with self.journal() as j:
            self.assertEqual(j.prepare(self.req()).status,'OUTCOME_UNKNOWN')
            with self.assertRaises(IntentIntegrityError): j.withdraw(self.cid,self.broker)
            with self.assertRaises(IntentIntegrityError): j.mark_external_outcome_unknown(self.cid,evidence_reference='again')

    def test_withdraw_only_unsubmitted_local_intent(self):
        with self.journal() as j:
            j.prepare(self.req())
            a=j.withdraw(self.cid,self.broker)
            self.assertEqual(a.status,'WITHDRAWN')
            self.assertEqual(j.withdraw(self.cid,self.broker),a)
            with self.assertRaises(IntentIntegrityError): j.reconcile_observed(self.broker,self.cid)

    def test_ambiguous_broker_recovery_read_only(self):
        with self.journal() as j:
            j.prepare(self.req())
            j.mark_external_outcome_unknown(self.cid,evidence_reference='external-ambiguous-1')
            self.broker.ambiguous_next_submit=True
            from broker.port import OrderOutcomeUnknown
            with self.assertRaises(OrderOutcomeUnknown): self.broker.submit_order(self.req())
            observed=j.reconcile_observed(self.broker,self.cid)
            self.assertEqual(observed.status,'BROKER_OPEN')
            self.assertEqual(observed.broker_order_id,'SIM-1')
            self.assertEqual(len(j.events(self.cid)),3)

    def test_partial_and_full_fill_monotone_with_order_specific_activities(self):
        with self.journal() as j:
            j.prepare(self.req())
            self.broker.submit_order(self.req())
            first=j.reconcile_observed(self.broker,self.cid)
            self.assertEqual(first.status,'BROKER_OPEN')
            self.broker.fill(self.cid,D('0.5'),D('101'))
            partial=j.reconcile_observed(self.broker,self.cid)
            self.assertEqual((partial.status,partial.observed_filled_quantity),('PARTIALLY_FILLED',D('.5')))
            self.broker.fill(self.cid,D('1.5'),D('100'))
            filled=j.reconcile_observed(self.broker,self.cid)
            self.assertEqual((filled.status,filled.observed_filled_quantity),('FILLED',D('2')))
            self.assertEqual(j.reconcile_observed(self.broker,self.cid),filled)
        with self.journal() as j:
            self.assertEqual(j.get(self.cid),filled)

    def test_no_broker_order_is_unknown_and_journal_does_not_change(self):
        with self.journal() as j:
            original=j.prepare(self.req())
            with self.assertRaises(IntentIntegrityError): j.reconcile_observed(self.broker,self.cid)
            self.assertEqual(j.get(self.cid),original)

    def test_mismatched_order_refused(self):
        with self.journal() as j:
            old=j.prepare(self.req())
            self.broker.submit_order(self.req(qty='3'))
            with self.assertRaises(IntentIntegrityError): j.reconcile_observed(self.broker,self.cid)
            self.assertEqual(j.get(self.cid),old)

    def test_missing_fill_activity_refused_without_committing(self):
        with self.journal() as j:
            j.prepare(self.req())
            self.broker.submit_order(self.req())
            self.broker.fill(self.cid,D('1'),D('100'))
            self.broker.activities.clear()
            with self.assertRaises(IntentIntegrityError): j.reconcile_observed(self.broker,self.cid)
            self.assertEqual(j.get(self.cid).status,'PREPARED')

    def test_rejected_account_and_venue_refused(self):
        with self.journal() as j:
            before=j.prepare(self.req())
            other=SimulatedBroker()
            other.venue='wrong'
            with self.assertRaises(IntentIntegrityError): j.reconcile_observed(other,self.cid)
            self.broker.submit_order(self.req())
            self.broker.get_account=lambda: Account('OTHER','USD',D('100'),D('100'),D('100'),'ACTIVE')
            with self.assertRaises(IntentIntegrityError): j.reconcile_observed(self.broker,self.cid)
            self.assertEqual(j.get(self.cid),before)

    def test_hash_chain_detects_tampering_on_reopen(self):
        with self.journal() as j: j.prepare(self.req())
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE events SET detail='tampered' WHERE revision=1")
        db.close()
        with self.assertRaises(IntentIntegrityError): self.journal()

    def test_materialized_state_tampering_detected_on_reopen(self):
        with self.journal() as j: j.prepare(self.req())
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE intents SET status='FILLED' WHERE client_id=?",(self.cid,))
        db.close()
        with self.assertRaises(IntentIntegrityError): self.journal()

    def test_unrecognized_broker_status_refused_without_mutation(self):
        with self.journal() as j:
            before=j.prepare(self.req())
            self.broker.submit_order(self.req())
            self.broker.orders[self.cid]=replace(self.broker.orders[self.cid],status='mystery')
            with self.assertRaises(IntentIntegrityError): j.reconcile_observed(self.broker,self.cid)
            self.assertEqual(j.get(self.cid),before)

    def test_reconcile_canceled_partial_fill(self):
        with self.journal() as j:
            j.prepare(self.req())
            self.broker.submit_order(self.req())
            self.broker.fill(self.cid,D('0.25'),D('99'))
            self.broker.cancel_order('SIM-1')
            state=j.reconcile_observed(self.broker,self.cid)
            self.assertEqual(state.status,'BROKER_CANCELED')
            self.assertEqual(state.observed_filled_quantity,D('0.25'))
            self.assertEqual(j.reconcile_observed(self.broker,self.cid),state)

    def test_prepare_rollback_if_event_insert_fails(self):
        with self.journal() as j:
            j._db.execute("CREATE TRIGGER stop_event BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'failure'); END")
            with self.assertRaises(sqlite3.IntegrityError): j.prepare(self.req())
            self.assertIsNone(j.get(self.cid))
            self.assertEqual(j._db.execute('SELECT COUNT(*) FROM events').fetchone()[0],0)

    def test_observed_snapshot_transaction_rollback(self):
        with self.journal() as j:
            before=j.prepare(self.req())
            self.broker.submit_order(self.req())
            j._db.execute("CREATE TRIGGER stop_observation BEFORE INSERT ON events WHEN NEW.action='OBSERVED' BEGIN SELECT RAISE(ABORT,'failure'); END")
            with self.assertRaises(sqlite3.IntegrityError): j.reconcile_observed(self.broker,self.cid)
            self.assertEqual(j.get(self.cid),before)

    def test_not_a_real_broker_account_or_execution(self):
        with self.journal() as j:
            self.assertEqual(j.prepare(self.req()).status,'PREPARED')
            self.assertFalse(hasattr(j,'submit_order'))
            self.assertFalse(hasattr(j,'cancel_order'))


if __name__=='__main__': unittest.main()
