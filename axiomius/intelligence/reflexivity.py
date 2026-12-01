"""Relative-volume strength proxy; not a validated model of market reflexivity."""
from decimal import Decimal


def compute_reflexivity(features, state, prior_volumes, config):
    if state == 'warmup' or not prior_volumes:
        return Decimal('0')
    baseline = sum(prior_volumes, Decimal('0')) / Decimal(len(prior_volumes))
    if baseline <= 0:
        return Decimal('0')
    return min(Decimal('1'), features['volume'] / baseline / config.reflexivity_scale)
