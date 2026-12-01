"""Size at modeled stop execution plus fees, subject to cash and gross exposure caps."""
from decimal import Decimal, ROUND_DOWN


class RiskEngine:
    def __init__(self, config):
        self.config = config

    def allow_trade(self, equity: Decimal, peak_equity: Decimal) -> bool:
        return equity > 0 and peak_equity > 0 and (peak_equity - equity) / peak_equity < self.config.max_drawdown

    def size(self, equity: Decimal, cash: Decimal, fill_price: Decimal) -> Decimal:
        if equity <= 0 or cash <= 0 or fill_price <= 0:
            return Decimal('0')
        fee = self.config.fee_bps / Decimal('10000')
        slip = self.config.slippage_bps / Decimal('10000')
        stop_mark = fill_price * (Decimal('1') - self.config.stop_pct)
        projected_exit = stop_mark * (Decimal('1') - slip)
        # Entry fee, exit fee, and assumed sell-side slippage all count as risk.
        unit_stop_risk = fill_price * (Decimal('1') + fee) - projected_exit * (Decimal('1') - fee)
        exposure_budget = min(equity * self.config.max_exposure, cash / (Decimal('1') + fee))
        risk_budget = equity * self.config.risk_per_trade
        qty = min(exposure_budget / fill_price, risk_budget / unit_stop_risk)
        return (qty / self.config.quantity_step).to_integral_value(rounding=ROUND_DOWN) * self.config.quantity_step
