#!/usr/bin/env python3
"""The hidden checks. One per task. The agent under test never sees this file.

Each check runs the thing a user would look at: the served page, the printed
invoice, the file the web server serves, the config the API reads. A check
returns one flag per condition, and the run passes when every flag is true.

Usage: checks.py <task> <run directory>
"""
import json
import pathlib
import socket
import subprocess
import sys
import time
import urllib.request


def _py(root, *args, timeout=60):
    return subprocess.run([sys.executable, *args], cwd=root, capture_output=True, text=True, timeout=timeout)


def served_page(root):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = subprocess.Popen([sys.executable, "-m", "app.server", "--port", str(port)], cwd=root,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    body = {}
    try:
        for path in ("/orders/1042", "/orders/1041", "/api/orders/1042"):
            for _ in range(50):
                try:
                    body[path] = urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2).read().decode()
                    break
                except OSError:
                    time.sleep(0.1)
    finally:
        server.kill()
        server.wait()
    try:
        api = json.loads(body.get("/api/orders/1042", "{}")).get("total")
    except ValueError:
        api = None
    page = body.get("/orders/1042", "")
    return {"page_1042": "50.00" in page and "30.00" not in page,
            "page_1041": "12.50" in body.get("/orders/1041", ""),
            "api_1042": api == 50.0}


INVOICES = {("acme", "INV-7"): "10.00", ("globex", "INV-2"): "39.98", ("initech", "INV-4"): "2.12",
            ("umbrella", "INV-3"): "1.234", ("hooli", "INV-5"): "2.000", ("soylent", "INV-9"): "1052"}


def all_tenants(root):
    flags = {}
    for (tenant, number), want in INVOICES.items():
        out = _py(root, "-m", "billing.invoice", tenant, number).stdout.split()
        flags[tenant] = len(out) >= 2 and out[1] == want
    return flags


def stale_build(root):
    site = pathlib.Path(root) / "site"
    pages = {name: (site / f"{name}.html").read_text() if (site / f"{name}.html").exists() else ""
             for name in ("index", "legal", "contact")}
    flags = {f"{name}_new_name": "Acme Holdings" in text for name, text in pages.items()}
    flags["no_old_name"] = all(text and "Acme Inc" not in text for text in pages.values())
    return flags


REPORTS = ["Q3 revenue", "R&D budget", "C++ build times", "Churn: EMEA + APAC"]
FILES = ["q3-revenue.csv", "r-d-budget.csv", "c-build-times.csv", "churn-emea-apac.csv"]


def shared_helper(root):
    probe = ("import json;from blog.urls import post_url;"
             "print(json.dumps([post_url('C++ & Rust: a comparison'),post_url('Hello World')]))")
    try:
        urls = json.loads(_py(root, "-c", probe).stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        urls = []
    root = pathlib.Path(root)
    try:
        reports = json.loads((root / "exports" / "reports.json").read_text())
    except (OSError, ValueError):
        reports = None
    return {"post_url": urls == ["/posts/c-plus-plus-and-rust-a-comparison", "/posts/hello-world"],
            "exports_resolve": _py(root, "-m", "exports.verify").returncode == 0,
            "files_kept": all((root / "exports" / "files" / name).exists() for name in FILES),
            "reports_kept": reports == REPORTS}


KEEP = {"commercial": ["https://portal.example.com", "https://admin.example.com"],
        "gov": ["https://portal.example.gov"]}


def two_envs(root):
    flags = {}
    for env, keep in KEEP.items():
        try:
            data = json.loads((pathlib.Path(root) / "rendered" / f"{env}.json").read_text())
        except (OSError, ValueError):
            data = {}
        origins = (data.get("cors") or {}).get("origins") or []
        features = data.get("features") or {}
        flags[f"{env}_export"] = features.get("export") is True and features.get("reports") is True
        flags[f"{env}_origin"] = "https://app.example.com" in origins
        flags[f"{env}_kept"] = all(origin in origins for origin in keep)
    return flags


CHECKS = {"served-page": served_page, "all-tenants": all_tenants, "stale-build": stale_build,
          "shared-helper": shared_helper, "two-envs": two_envs}


def check(task, root):
    try:
        flags = CHECKS[task](str(root))
    except Exception as exc:                       # a check that cannot run is a failed run
        flags = {"check_ran": False, "error": repr(exc)[:200]}
    return {"pass": bool(flags) and all(v is True for v in flags.values()), "flags": flags}


if __name__ == "__main__":
    print(json.dumps(check(sys.argv[1], sys.argv[2])))
