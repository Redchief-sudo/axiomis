"""Axiomis Rev.2.5: evidence-preserving offline replay; never submits broker orders."""
import argparse
import json
import sqlite3
from collections import deque
from dataclasses import fields
from decimal import Decimal
from pathlib import Path

from agents.momentum_agent import momentum_decision
from core.config import Config
from core.store import Ledger, dec
from data.feature_engine import build_features
from data.ingestion import load_bars_snapshot
from execution.executor import ReplayExecutor
from intelligence.reflexivity import compute_reflexivity
from intelligence.state_model import classify_state
from meta.controller import decide
from risk.engine import RiskEngine
from risk.exit_logic import should_exit

ZERO = Decimal('0')
ONE = Decimal('1')


def replay(csv_path, db_path, config=None, *, max_bars=None):
    config = config if config is not None else Config()
    if not isinstance(config, Config):
        raise ValueError('config must be Config')
    if max_bars is not None and (type(max_bars) is not int or max_bars < 0):
        raise ValueError('max_bars cannot be negative and must be an integer')
    bars, data_hash = load_bars_snapshot(csv_path)
    ledger = Ledger(db_path, config, data_hash)
    risk = RiskEngine(config)
    executor = ReplayExecutor(config)
    try:
        ledger.assert_prefix(bars)
        ledger.assert_runtime_source_unchanged()
        last = ledger.last_sequence()
        provenance_id = ledger.begin_input_record(data_hash, len(bars), last)
        states = deque((row[0] for row in ledger.db.execute(
            'SELECT state FROM observations ORDER BY sequence DESC LIMIT ?',
            (config.state_window,)).fetchall()[::-1]), maxlen=config.state_window)
        volumes = deque((dec(row[0]) for row in ledger.db.execute(
            'SELECT volume FROM observations ORDER BY sequence DESC LIMIT ?',
            (config.volume_window,)).fetchall()[::-1]), maxlen=config.volume_window)
        prices = deque((dec(row[0]) for row in ledger.db.execute(
            'SELECT price FROM observations ORDER BY sequence DESC LIMIT ?',
            (config.state_window,)).fetchall()[::-1]), maxlen=config.state_window)
        remaining = len(bars) - last if max_bars is None else min(len(bars) - last, max_bars)
        for seq in range(last + 1, last + remaining + 1):
            bar = bars[seq - 1]
            features = build_features(bar)
            state = classify_state(features, list(volumes), config)
            reflexivity = compute_reflexivity(features, state, list(volumes), config)
            with ledger.db:
                cash = dec(ledger.get('cash'))
                qty = dec(ledger.get('qty'))
                entry = dec(ledger.get('entry_price'))
                entry_fee = dec(ledger.get('entry_fee'))
                realized = dec(ledger.get('realized_pnl'))
                peak = dec(ledger.get('peak_equity'))
                pending = ledger.get('pending')
                pending_reason = ledger.get('pending_reason')
                status = ledger.get('risk_status')
                if status not in ('ACTIVE', 'DRAWDOWN_STOPPED'):
                    raise RuntimeError('Invalid persisted risk status')
                if cash < 0 or qty < 0 or peak <= 0 or ((qty == 0) != (entry == 0 and entry_fee == 0)):
                    raise RuntimeError('Inconsistent persisted accounting state')
                if (pending not in ('', 'buy', 'sell') or (pending == 'sell' and qty <= 0)
                        or (pending == 'buy' and qty != 0)
                        or (status == 'DRAWDOWN_STOPPED' and pending == 'buy')):
                    raise RuntimeError('Inconsistent persisted pending order state')
                fill = None
                events = []
                if pending == 'sell':
                    fill_price, fee_fraction = executor.quote_fill('sell', bar.price)
                    proceeds = fill_price * qty
                    fee = proceeds * fee_fraction
                    trade_pnl = (fill_price - entry) * qty - fee - entry_fee
                    cash += proceeds - fee
                    realized += trade_pnl
                    fill = ('sell', qty, fill_price, fee, trade_pnl, pending_reason)
                    qty, entry, entry_fee = ZERO, ZERO, ZERO
                elif pending == 'buy':
                    fill_price, fee_fraction = executor.quote_fill('buy', bar.price)
                    equity_before = cash
                    if status != 'ACTIVE' or not risk.allow_trade(equity_before, peak):
                        events.append(('buy_rejected', 'drawdown_gate'))
                    else:
                        buy_qty = risk.size(equity_before, cash, fill_price)
                        cost = fill_price * buy_qty
                        fee = cost * fee_fraction
                        if buy_qty > 0 and cost + fee <= cash:
                            cash -= cost + fee
                            qty, entry, entry_fee = buy_qty, fill_price, fee
                            fill = ('buy', qty, fill_price, fee, ZERO, pending_reason)
                        else:
                            events.append(('buy_rejected', 'insufficient_cash_or_quantity'))
                # Estimated immediately liquidatable equity, including modeled exit costs.
                sell_price, sell_fee = executor.quote_fill('sell', bar.price)
                equity = cash + qty * sell_price * (ONE - sell_fee)
                peak = max(peak, equity)
                if status == 'ACTIVE' and not risk.allow_trade(equity, peak):
                    status = 'DRAWDOWN_STOPPED'
                    events.append(('risk_stop', 'maximum_drawdown_breached'))
                states.append(state)
                if qty > 0:
                    reason = ('drawdown_exit' if status == 'DRAWDOWN_STOPPED' else
                              should_exit({'entry_price': entry}, bar.price, list(states), config))
                    next_signal, next_reason = ('sell', reason) if reason else ('', '')
                elif status == 'ACTIVE':
                    action = decide(momentum_decision(state, list(states), reflexivity,
                                                       list(prices), bar.price, config))
                    next_signal = 'buy' if action == 'long' else ''
                    next_reason = 'momentum_signal' if next_signal else ''
                else:
                    next_signal, next_reason = '', ''
                decision = next_signal if next_signal else ('risk_stopped' if status != 'ACTIVE' else 'hold')
                ledger.db.execute('INSERT INTO observations(sequence,timestamp,price,volume,state,reflexivity,decision,equity,peak_equity) VALUES (?,?,?,?,?,?,?,?,?)',
                    (seq, bar.timestamp, str(bar.price), str(bar.volume), state, str(reflexivity), decision, str(equity), str(peak)))
                if fill:
                    side, size, price, fee, pnl, reason = fill
                    ledger.db.execute('INSERT INTO fills(sequence,timestamp,side,quantity,price,fee,realized_pnl,reason) VALUES (?,?,?,?,?,?,?,?)',
                        (seq, bar.timestamp, side, str(size), str(price), str(fee), str(pnl), reason))
                for event_type, reason in events:
                    ledger.db.execute('INSERT INTO events(sequence,event_type,reason) VALUES (?,?,?)',
                                      (seq, event_type, reason))
                ledger.assert_runtime_source_unchanged()
                ledger.advance_input_record(provenance_id, seq)
                for key, value in {'cash': cash, 'qty': qty, 'entry_price': entry, 'entry_fee': entry_fee,
                                   'realized_pnl': realized, 'peak_equity': peak, 'pending': next_signal,
                                   'pending_reason': next_reason, 'risk_status': status}.items():
                    ledger.set(key, value)
            volumes.append(bar.volume)
            prices.append(bar.price)
        with ledger.db:
            ledger.assert_runtime_source_unchanged()
            ledger.set('input_hash', data_hash)
            ledger.complete_input_record(provenance_id)
        last_row = ledger.db.execute('SELECT equity FROM observations ORDER BY sequence DESC LIMIT 1').fetchone()
        return {'mode': 'OFFLINE_REPLAY_ONLY', 'observations': ledger.last_sequence(),
                'total_bars': len(bars), 'cash': ledger.get('cash'), 'position_qty': ledger.get('qty'),
                'marked_equity': last_row[0] if last_row else str(config.starting_cash),
                'realized_pnl': ledger.get('realized_pnl'),
                'risk_status': ledger.get('risk_status'),
                'fill_count': ledger.db.execute('SELECT COUNT(*) FROM fills').fetchone()[0],
                'rejection_count': ledger.db.execute("SELECT COUNT(*) FROM events WHERE event_type='buy_rejected'").fetchone()[0],
                'pending_next_bar': ledger.get('pending') or None, 'db': str(db_path)}
    finally:
        ledger.close()


def main():
    parser = argparse.ArgumentParser(description='Axiomis Rev.2.5 offline replay — no broker orders')
    parser.add_argument('--csv', required=True, help='Historical UTC ISO8601 CSV: timestamp,price,volume')
    parser.add_argument('--db', required=True, help='SQLite result path')
    parser.add_argument('--max-bars', type=int, help='Maximum bars this invocation')
    for field in fields(Config):
        if field.name in ('state_window', 'volume_window', 'signal_state_window', 'early_trend_min_count', 'price_momentum_bars', 'exhaustion_bars'):
            parser.add_argument('--' + field.name.replace('_', '-'), type=int, default=field.default)
        elif field.name == 'symbol':
            parser.add_argument('--symbol', default=field.default)
        else:
            parser.add_argument('--' + field.name.replace('_', '-'), default=str(field.default))
    args = parser.parse_args()
    try:
        cfg = Config(**{field.name: getattr(args, field.name) for field in fields(Config)})
        print(json.dumps(replay(args.csv, args.db, cfg, max_bars=args.max_bars), indent=2))
    except (ValueError, RuntimeError, sqlite3.Error, OSError) as exc:
        parser.exit(2, f'Replay refused: {exc}\n')


if __name__ == '__main__':
    main()
