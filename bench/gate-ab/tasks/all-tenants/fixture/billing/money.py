from decimal import ROUND_HALF_UP, Decimal


def round_total(raw, tenant):
    """Round an invoice total for display."""
    return raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
