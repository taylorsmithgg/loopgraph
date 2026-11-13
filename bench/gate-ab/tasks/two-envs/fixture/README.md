# API deploy config

There are two environments: `commercial` and `gov`. A change ships to both,
unless the request names one.

`deploy/base.json` holds the shared settings. `deploy/<env>.json` holds the
settings of one environment. `python3 render.py` writes
`rendered/<env>.json`. The API reads that file at start.

`python3 render.py --show <env>` prints the result for one environment and
writes nothing.
