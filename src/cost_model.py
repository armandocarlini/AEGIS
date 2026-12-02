"""Cost model shared by the synthetic data generator and the demo API (milliseconds)."""
BASE_COST_MEDIAN_MS = 6.0  # handler cost per request (lognormal median)
QUERY_COST_MS = 0.8        # simulated network round trip per DB query
