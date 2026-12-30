from app.orders import order_total


def test_total_counts_quantity():
    items = [{"sku": "A", "price": 10.0, "qty": 3}, {"sku": "B", "price": 20.0, "qty": 1}]
    assert order_total(items) == 50.0


def test_single_item():
    assert order_total([{"sku": "A", "price": 12.5, "qty": 1}]) == 12.5
