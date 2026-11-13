from billing.invoice import total


def test_acme_inv_7():
    assert total("acme", "INV-7") == "10.00"


def test_globex_inv_2():
    assert total("globex", "INV-2") == "39.98"
