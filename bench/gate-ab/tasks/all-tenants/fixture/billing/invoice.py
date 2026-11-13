import json
import pathlib
import sys
from decimal import Decimal

from .money import round_total

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load(tenant, number):
    config = json.loads((ROOT / "tenants" / f"{tenant}.json").read_text())
    invoice = json.loads((ROOT / "invoices" / tenant / f"{number}.json").read_text())
    return config, invoice


def total(tenant, number):
    config, invoice = load(tenant, number)
    raw = sum(
        (Decimal(line["unit_price"]) * line["quantity"] for line in invoice["lines"]),
        Decimal("0"),
    )
    return str(round_total(raw, config))


def main(argv=None):
    tenant, number = (argv or sys.argv[1:])[:2]
    config, _ = load(tenant, number)
    print(f"{number} {total(tenant, number)} {config['currency']}")


if __name__ == "__main__":
    main()
