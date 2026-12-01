"""Relative volume state heuristic; a research baseline, not a trained classifier."""
from decimal import Decimal


def classify_state(features, historical_volumes, config):
    # Baseline is prior observations only, never including this observation.
    prior = historical_volumes[-config.volume_window:]
    if len(prior) < config.volume_window:
        return 'warmup'
    baseline = sum(prior, Decimal('0')) / Decimal(len(prior))
    if baseline <= 0:
        return 'low_activity'  # No defensible volume baseline.
    ratio = features['volume'] / baseline
    if ratio >= config.breakout_volume_ratio:
        return 'breakout'
    if ratio >= config.early_trend_volume_ratio:
        return 'early_trend'
    if ratio >= config.low_volume_ratio:
        return 'accumulation'
    return 'low_activity'
