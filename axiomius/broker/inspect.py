"""Explicit read-only Alpaca paper inspection CLI. Never places orders."""
import argparse
import json
from decimal import Decimal, InvalidOperation

from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.port import BrokerError, BrokerNotFound
from broker.integrity import inspect_order_by_id, reconcile_snapshot, recover_by_client_order_id


def main():
    parser = argparse.ArgumentParser(description='Axiomis Rev.3 ALPACA PAPER READ-ONLY inspection')
    parser.add_argument('--symbol', help='Optional US equity quote symbol (IEX by default)')
    order_lookup = parser.add_mutually_exclusive_group()
    order_lookup.add_argument('--client-order-id', help='Read-only order recovery lookup')
    order_lookup.add_argument('--order-id', help='Direct read-only lookup by broker order UUID')
    parser.add_argument('--expected-account-id', help='Expected active USD account for --order-id')
    parser.add_argument('--expected-positions-json', help='Optional independent JSON symbol-to-quantity snapshot')
    args = parser.parse_args()
    if args.order_id is not None:
        if args.expected_account_id is None:
            parser.error('--order-id requires --expected-account-id')
        if args.symbol is not None or args.expected_positions_json is not None:
            parser.error('--order-id cannot be combined with quote or position inspection')
    elif args.expected_account_id is not None:
        parser.error('--expected-account-id requires --order-id')
    try:
        broker = AlpacaPaperReadOnly.from_environment()
        if args.order_id is not None:
            try:
                order = inspect_order_by_id(broker, args.order_id, expected_account_id=args.expected_account_id)
            except BrokerNotFound:
                parser.exit(2, 'Broker inspection refused: order not visible. Outcome remains unknown.\n')
            result = {
                'mode': 'ALPACA_PAPER_READ_ONLY',
                'order': {'order_id': order.order_id, 'client_order_id': order.client_order_id,
                          'symbol': order.symbol, 'side': order.side, 'status': order.status,
                          'quantity': str(order.quantity), 'filled_quantity': str(order.filled_quantity),
                          'replaces_order_id': order.replaces_order_id,
                          'replaced_by_order_id': order.replaced_by_order_id},
                'finality': 'UNVERIFIED',
                'dispatch_authorized': False,
                'release_authorized': False,
            }
            print(json.dumps(result, indent=2))
            return
        account = broker.get_account()
        positions = broker.get_positions()
        clock = broker.get_clock()
        result = {'mode': 'ALPACA_PAPER_READ_ONLY', 'account_status': account.status,
                  'account_currency': account.currency, 'cash': str(account.cash),
                  'equity': str(account.equity), 'market_open': clock.is_open,
                  'positions': [{'symbol': p.symbol, 'quantity': str(p.quantity)} for p in positions]}
        if args.symbol:
            q = broker.get_latest_quote(args.symbol)
            result['quote'] = {'symbol': q.symbol, 'bid': str(q.bid), 'ask': str(q.ask),
                               'timestamp': q.timestamp, 'feed': broker.stock_feed}
        if args.client_order_id:
            order = recover_by_client_order_id(broker, args.client_order_id)
            result['order'] = {'client_order_id': order.client_order_id,
                               'status': order.status, 'filled_quantity': str(order.filled_quantity)}
        if args.expected_positions_json:
            with open(args.expected_positions_json, encoding='utf-8') as handle:
                raw = json.load(handle)
            if not isinstance(raw, dict):
                raise ValueError('Expected position snapshot must be JSON object')
            expected = {}
            for key, value in raw.items():
                if not isinstance(key, str) or not key or isinstance(value, bool) or not isinstance(value, (str, int, float)):
                    raise ValueError('Invalid expected position symbol or quantity')
                try:
                    quantity = Decimal(str(value))
                except (InvalidOperation, ValueError, TypeError) as exc:
                    raise ValueError('Invalid expected position quantity') from exc
                if not quantity.is_finite() or quantity < 0:
                    raise ValueError('Expected position quantity must be nonnegative and finite')
                expected[key] = quantity
            check = reconcile_snapshot(broker, expected)
            result['reconciliation'] = {'matched': check.matched, 'differences': check.differences}
        print(json.dumps(result, indent=2))
        if 'reconciliation' in result and not result['reconciliation']['matched']:
            parser.exit(2, 'Broker inspection refused: reconciliation mismatch\n')
    except (BrokerError, ValueError, OSError, TypeError, json.JSONDecodeError) as exc:
        # No credentials or raw broker response bodies in error text.
        parser.exit(2, f'Broker inspection refused: {exc}\n')


if __name__ == '__main__':
    main()
