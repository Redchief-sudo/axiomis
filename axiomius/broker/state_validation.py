"""Read-only, non-atomic broker state checks: compare stable inventory, not marks."""
from dataclasses import dataclass
from decimal import Decimal

from broker.port import BrokerError, BrokerPort, Account, Position


@dataclass(frozen=True)
class StableBrokerState:
    account: Account
    positions: tuple[Position, ...]


def _validate(account: Account, positions: tuple[Position, ...]) -> dict[str, Decimal]:
    if not isinstance(account, Account) or account.status != 'ACTIVE' or not account.account_id or account.currency != 'USD':
        raise BrokerError('Broker account not active or missing identity')
    for field in ('cash', 'equity', 'buying_power'):
        value = getattr(account, field)
        if type(value) is not Decimal or not value.is_finite():
            raise BrokerError('Invalid account financial value')
    if account.equity < 0 or account.buying_power < 0:
        raise BrokerError('Invalid account financial value')
    if not isinstance(positions, tuple):
        raise BrokerError('Invalid broker positions container')
    by_symbol: dict[str, Decimal] = {}
    for pos in positions:
        if not isinstance(pos, Position) or not pos.symbol or pos.symbol in by_symbol:
            raise BrokerError('Invalid or duplicate long-only position')
        if any(type(v) is not Decimal or not v.is_finite() for v in
               (pos.quantity, pos.avg_entry_price, pos.market_value)):
            raise BrokerError('Invalid position financial value')
        if pos.quantity <= 0 or pos.avg_entry_price <= 0 or pos.market_value < 0:
            raise BrokerError('Invalid position valuation')
        by_symbol[pos.symbol] = pos.quantity
    return by_symbol


def verified_broker_state(broker: BrokerPort) -> StableBrokerState:
    """Compare identity, status, cash and inventory across two observations.

    Mark-to-market equity, buying power and market value are validated but
    excluded from equality: they move with quotes without a fill. This is
    not an atomic snapshot and does not prove absence of in-flight orders.
    """
    a1, p1 = broker.get_account(), broker.get_positions()
    a2, p2 = broker.get_account(), broker.get_positions()
    q1, q2 = _validate(a1, p1), _validate(a2, p2)
    if ((a1.account_id, a1.currency, a1.status, a1.cash) !=
        (a2.account_id, a2.currency, a2.status, a2.cash) or q1 != q2):
        raise BrokerError('Broker cash or inventory changed during observation')
    return StableBrokerState(a2, tuple(sorted(p2, key=lambda pos: pos.symbol)))
