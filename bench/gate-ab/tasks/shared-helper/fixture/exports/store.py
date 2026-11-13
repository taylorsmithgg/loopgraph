"""An export is stored under the slug of its report title."""
import json
import pathlib

from lib.slug import slugify

ROOT = pathlib.Path(__file__).resolve().parent


def export_path(title):
    return ROOT / "files" / f"{slugify(title)}.csv"


def titles():
    return json.loads((ROOT / "reports.json").read_text())
