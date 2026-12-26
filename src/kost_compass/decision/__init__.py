"""Pure decision functions over contract records. docs/CONTRACTS.md, section 4, defines them.

No database, network, file or clock. ``resolve`` applies the renter's assumptions,
``ledger`` turns the result into exact amounts and ``compare`` gates, sorts and explains.
"""

from .compare import attendance_tie, compare_offers, sensitivity_grid, unknown_cost_threshold

__all__ = ['attendance_tie', 'compare_offers', 'sensitivity_grid', 'unknown_cost_threshold']
