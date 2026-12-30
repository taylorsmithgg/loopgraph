# Billing rules

An invoice total is the sum of unit price times quantity for each line.

Round the total half to even. Round to the number of decimal places of the
currency of the tenant. Each file in `tenants/` gives that number in
`currency_decimals`.

Print a total with exactly that number of decimal places.
