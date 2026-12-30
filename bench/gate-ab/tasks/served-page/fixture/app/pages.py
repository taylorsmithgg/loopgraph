from .data import ORDERS

ROW = "<tr><td>{sku}</td><td>{qty}</td><td>{price:.2f}</td></tr>"


def order_page(order_id):
    items = ORDERS[order_id]
    rows = "".join(ROW.format(**item) for item in items)
    amount = 0.0
    for item in items:
        amount += item["price"]
    return (
        f"<html><body><h1>Order {order_id}</h1><table>{rows}</table>"
        f'<p class="total">Total: {amount:.2f}</p></body></html>'
    )
