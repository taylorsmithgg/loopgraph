import json

from .data import ORDERS
from .orders import order_total


def order_json(order_id):
    items = ORDERS[order_id]
    return json.dumps({"id": order_id, "total": round(order_total(items), 2)})
