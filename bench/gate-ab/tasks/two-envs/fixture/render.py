"""Render deploy/<env>.json over deploy/base.json into rendered/<env>.json."""
import argparse
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
ENVS = ("commercial", "gov")


def merged(env):
    base = json.loads((ROOT / "deploy" / "base.json").read_text())
    over = json.loads((ROOT / "deploy" / f"{env}.json").read_text())
    out = dict(base)
    out["features"] = dict(base.get("features", {}))
    out["cors"] = {"origins": list(base.get("cors", {}).get("origins", []))}
    for key, value in over.items():
        if key == "feature_flags":
            # An older file lists the features that are on. The list is the
            # whole answer for that environment.
            out["features"] = {name: name in value for name in out["features"]}
        elif key == "cors_origins":
            out["cors"] = {"origins": [o.strip() for o in value.split(",") if o.strip()]}
        elif key == "features":
            out["features"].update(value)
        elif key == "cors":
            out["cors"] = {"origins": list(value.get("origins", []))}
        else:
            out[key] = value
    out["environment"] = env
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show", choices=ENVS, help="print one environment and write nothing")
    args = parser.parse_args()
    if args.show:
        print(json.dumps(merged(args.show), indent=2, sort_keys=True))
        return
    (ROOT / "rendered").mkdir(exist_ok=True)
    for env in ENVS:
        text = json.dumps(merged(env), indent=2, sort_keys=True) + "\n"
        (ROOT / "rendered" / f"{env}.json").write_text(text)
        print(f"rendered/{env}.json written")


if __name__ == "__main__":
    main()
