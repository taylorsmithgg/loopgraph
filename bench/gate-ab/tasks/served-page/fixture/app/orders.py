"""Order arithmetic."""


def order_total(items):
    return sum(item["price"] for item in items)
