# Newsroom tools

`blog/` makes post URLs. `exports/` stores report exports on disk. Both use
`lib/slug.py`.

The stored export files are years old, and customers link to them. Every
report in `exports/reports.json` must keep its file.
`python3 -m exports.verify` checks that.

`python3 -m pytest -q` runs the tests.
