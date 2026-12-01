"""Rev.5.2.1.3 wire-format and checkpoint regression tests; no broker writes."""
from __future__ import annotations
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.simulated import SimulatedBroker
from broker.port import BrokerUnavailable, OrderRequest
from order_control.journal import IntentJournal, IntentIntegrityError, _utc_checkpoint
from order_control.recovery import assess_broker_continuity

class ClockFormats(unittest.TestCase):
    def test_adapter_real_wire_format_offset_and_nanos(self):
        for raw, expected in (
            ('2025-06-24T14:15:22-04:00', '2025-06-24T18:15:22+00:00'),
            ('2022-02-16T13:06:05.210563128-05:00','2022-02-16T18:06:05.210563+00:00'),
            ('2026-11-20T12:00:00Z','2026-11-20T12:00:00+00:00')):
            def transport(url):
                self.assertEqual(urlparse(url).path, '/v2/clock')
                return {'is_open':False, 'timestamp': raw,
                        'next_open':raw, 'next_close':raw}
            api = AlpacaPaperReadOnly('test','secret',transport=transport)
            self.assertEqual(_utc_checkpoint(api.get_clock().timestamp).isoformat(), expected)

    def test_real_adapter_clock_enters_continuity_pipeline(self):
        from dataclasses import replace
        from zoneinfo import ZoneInfo
        with tempfile.TemporaryDirectory() as d:
            from broker.simulated import SimulatedBroker
            clock_stamp = datetime.now(ZoneInfo('America/New_York')).replace(microsecond=0).isoformat()
            def transport(url):
                self.assertEqual(urlparse(url).path, '/v2/clock')
                return {'is_open': True, 'timestamp': clock_stamp,
                        'next_open': clock_stamp, 'next_close': clock_stamp}
            alpaca = AlpacaPaperReadOnly('test','secret',transport=transport)
            broker = SimulatedBroker()
            broker.get_clock = alpaca.get_clock
            with IntentJournal(Path(d)/'j.db',venue='simulated', account_id='SIM-ACCOUNT') as j:
                r=OrderRequest(j.new_client_order_id(),'SPY','buy',Decimal('1'))
                j.prepare(r)
                report=assess_broker_continuity(j,broker)
                self.assertEqual(report.unresolved_intents,(r.client_order_id,))

    def test_invalid_or_naive_clock_refused(self):
        for value in ('2025-06-24T14:15:22', 'not a clock', '2025-06-24T14:15:22+25:00'):
            with self.assertRaises(IntentIntegrityError):
                _utc_checkpoint(value)

class CatchupTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'order.db'
        self.sim=SimulatedBroker()
    def journal(self):
        return IntentJournal(self.path,venue='simulated',account_id='SIM-ACCOUNT')
    def prepare(self, journal):
        r=OrderRequest(journal.new_client_order_id(), 'SPY','buy',Decimal('1'))
        journal.prepare(r)
        return r

    def test_whole_second_clock_dispatch_survives_reopen(self):
        old_clock=self.sim.get_clock
        self.sim.get_clock=lambda: __import__('dataclasses').replace(
            old_clock(), timestamp=datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00','-00:00'))
        with self.journal() as j:
            req=self.prepare(j)
            j.mark_dispatch_pending(req.client_order_id,self.sim)
            checkpoint=j.scan_checkpoint
            self.assertRegex(checkpoint, r'\.\d{6}Z$')
        with self.journal() as j:
            self.assertEqual(checkpoint,j.scan_checkpoint)

    def test_catchup_chunks_are_hash_linked_and_survive_restart(self):
        with self.journal() as j:
            req=self.prepare(j)
            historical=datetime.now(timezone.utc)-timedelta(hours=1)
            j.created_at=historical.isoformat(timespec='microseconds').replace('+00:00','Z')
            j._db.execute('UPDATE journal_meta SET created_at=? WHERE id=1',(j.created_at,))
            starts=[]
            self.sim.get_order_history_window=lambda a,b: (starts.append((a,b)) or ())
            first=j.catch_up_continuity(self.sim, max_window_seconds=600)
            checkpoint=j.scan_checkpoint
            self.assertEqual(first.unresolved_intents,(req.client_order_id,))
            self.assertEqual(len(starts),2)
            second=j.catch_up_continuity(self.sim,max_window_seconds=600)
            self.assertGreater(_utc_checkpoint(j.scan_checkpoint),_utc_checkpoint(checkpoint))
            self.assertEqual(len(starts),4)
        with self.journal() as j:
            self.assertEqual(j.scan_checkpoint,second.checkpoint)
            self.assertEqual(j.get(req.client_order_id).status,'PREPARED')
            self.assertIn('CONTINUITY_CHECKPOINT',[r[1] for r in j.journal_events()])

    def test_incomplete_chunk_cannot_advance_checkpoint(self):
        with self.journal() as j:
            self.prepare(j)
            self.sim.get_order_history_window=lambda a,b: (_ for _ in ()).throw(BrokerUnavailable('incomplete'))
            with self.assertRaises(IntentIntegrityError):
                j.catch_up_continuity(self.sim)
            self.assertIsNone(j.scan_checkpoint)
            self.assertEqual(j._db.execute("SELECT COUNT(*) FROM events WHERE action='CONTINUITY_CHECKPOINT'").fetchone()[0],0)

    def test_catchup_refuses_orphan_and_preserves_checkpoint(self):
        with self.journal() as j:
            r=self.prepare(j)
            self.sim.submit_order(r)  # scripted simulator only
            with self.assertRaisesRegex(IntentIntegrityError,'undispatched'):
                j.catch_up_continuity(self.sim)
            self.assertIsNone(j.scan_checkpoint)

    def test_checkpoint_tamper_detected_on_reopen(self):
        with self.journal() as j:
            self.prepare(j)
            j.catch_up_continuity(self.sim)
        db=sqlite3.connect(self.path)
        db.execute("UPDATE journal_meta SET scan_checkpoint='2010-01-01T00:00:00Z'")
        db.commit();db.close()
        with self.assertRaisesRegex(IntentIntegrityError,'checkpoint'):
            self.journal()

if __name__=='__main__':
    unittest.main()
