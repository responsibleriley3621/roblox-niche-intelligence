"""Roblox niche-intelligence collector.

Roblox exposes only *current* values. History exists only because we sampled it,
and gaps can never be backfilled -- so the sampler is append-only and never
rewrites a past reading.
"""
__version__ = "0.1.0"
