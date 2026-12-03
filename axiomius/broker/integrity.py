"""Read-only reconciliation and ambiguous-order recovery without side effects."""
from dataclasses import dataclass
from decimal import Decimal

from broker.port import Activity, BrokerError, BrokerPort, Order, OrderOutcomeUnknown


@dataclass(frozen=True)
class Reconciliation:
    matched: bool
    differences: tuple[str, ...]
    broker_positions: tuple
    broker_cash: Decimal


def reconcile_snapshot(broker: BrokerPort, expected_positions, *, expected_cash=None):
    """Compare broker truth to an independently provided expected snapshot.

    The offline replay ledger is NOT a broker ledger. Do not automatically use
    replay balances as expected values for a paper brokerage account.
    This is a point-in-time position/cash comparison; no account-wide fill history
    is read or claimed to have been reconciled. The account and position reads
    are non-atomic and must be performed on a quiescent account for strong evidence.
    """
    account = broker.get_account()
    positions = broker.get_positions()
    if account.status != 'ACTIVE':
        raise BrokerError('Broker account not active')
    actual = {}
    for pos in positions:
        if pos.symbol in actual or pos.quantity < 0:
            raise BrokerError('Duplicate or invalid broker position')
        actual[pos.symbol] = pos.quantity
    expected = {}
    for symbol, quantity in expected_positions.items():
        if not isinstance(quantity, Decimal) or not quantity.is_finite() or quantity < 0:
            raise ValueError('Expected quantities require nonnegative finite Decimal')
        if quantity:
            expected[symbol] = quantity
    differences = []
    for symbol in sorted(actual.keys() | expected.keys()):
        if actual.get(symbol, Decimal('0')) != expected.get(symbol, Decimal('0')):
            differences.append(f'position_mismatch:{symbol}')
    if expected_cash is not None:
        if not isinstance(expected_cash, Decimal) or not expected_cash.is_finite():
            raise ValueError('expected_cash must be finite Decimal')
        if account.cash != expected_cash:
            differences.append('cash_mismatch')
    return Reconciliation(not differences, tuple(differences), positions, account.cash)


def recover_by_client_order_id(broker: BrokerPort, client_order_id: str):
    """Read-only lookup of previously submitted order; never resubmits automatically.

    No result is UNKNOWN, not license to retry: provider consistency, outages,
    or activity delay may still hide an accepted order.
    """
    if not client_order_id:
        raise ValueError('client_order_id required')
    try:
        order = broker.get_order_by_client_order_id(client_order_id)
    except BrokerError as exc:
        raise OrderOutcomeUnknown('Could not conclusively recover order') from exc
    if order is None:
        raise OrderOutcomeUnknown('Order not found; outcome remains unknown')
    if not isinstance(order, Order) or order.client_order_id != client_order_id:
        raise BrokerError('Broker returned wrong client order ID')
    return order


def reconcile_order_fills(broker: BrokerPort, client_order_id: str):
    """Cross-check broker order quantity with FILL activities; no inferred fills.

    Broker reporting may lag, so a mismatch is a safety refusal, not proof of
    misconduct or authority to correct broker-side state.
    """
    order = recover_by_client_order_id(broker, client_order_id)
    if (not isinstance(order.order_id, str) or not order.order_id
            or not isinstance(order.quantity, Decimal) or not order.quantity.is_finite()
            or not isinstance(order.filled_quantity, Decimal) or not order.filled_quantity.is_finite()
            or order.quantity <= 0 or not 0 <= order.filled_quantity <= order.quantity):
        raise BrokerError('Invalid broker order identity or quantities')
    fills = broker.get_activities(order_id=order.order_id)
    if any(not isinstance(a, Activity) or a.order_id != order.order_id
           or a.symbol != order.symbol or a.side != order.side
           or not isinstance(a.quantity, Decimal) or not a.quantity.is_finite() or a.quantity <= 0
           or not isinstance(a.price, Decimal) or not a.price.is_finite() or a.price <= 0
           for a in fills):
        raise BrokerError('Broker fill identity or quantity mismatch')
    if sum((a.quantity for a in fills), Decimal('0')) != order.filled_quantity:
        raise BrokerError('Broker order and fill activity disagreement')
    return order, tuple(fills)
