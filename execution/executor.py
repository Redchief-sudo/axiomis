"""Deterministic offline fill assumptions; deliberately no live broker methods."""
from decimal import Decimal

class ReplayExecutor:
    def __init__(self, config):
        self.config = config

    def quote_fill(self, side: str, observed_price: Decimal) -> tuple[Decimal, Decimal]:
        if side not in ('buy', 'sell') or observed_price <= 0:
            raise ValueError('Invalid replay side or observation')
        slip = self.config.slippage_bps / Decimal('10000')
        fill_price = observed_price * (Decimal('1') + slip if side == 'buy' else Decimal('1') - slip)
        fee_fraction = self.config.fee_bps / Decimal('10000')
        return fill_price, fee_fraction

# No Executor.open()/close() alias: previously these logged without executing.
