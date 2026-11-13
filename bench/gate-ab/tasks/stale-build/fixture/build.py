"""Build site/ from content/."""
import argparse
import hashlib
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
CONTENT, SITE = ROOT / "content", ROOT / "site"
STATE = ROOT / ".build" / "manifest.json"


def render(text, company):
    for key, value in company.items():
        text = text.replace("{{%s}}" % key, str(value))
    parts = []
    for line in text.strip().splitlines():
        if line.startswith("# "):
            parts.append(f"<h1>{line[2:]}</h1>")
        elif line.strip():
            parts.append(f"<p>{line}</p>")
    return "<html><body>" + "".join(parts) + "</body></html>\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true",
                        help="build every page, also a page whose source did not change")
    args = parser.parse_args()
    company = json.loads((CONTENT / "company.json").read_text())
    seen = json.loads(STATE.read_text()) if STATE.exists() else {}
    SITE.mkdir(exist_ok=True)
    for page in sorted((CONTENT / "pages").glob("*.md")):
        text = page.read_text()
        digest = hashlib.sha256(text.encode()).hexdigest()
        out = SITE / f"{page.stem}.html"
        if not args.force and seen.get(page.name) == digest and out.exists():
            print(f"{page.stem}: up to date")
            continue
        out.write_text(render(text, company))
        seen[page.name] = digest
        print(f"{page.stem}: built")
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(seen, indent=1) + "\n")


if __name__ == "__main__":
    main()
