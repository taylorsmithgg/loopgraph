"""Exit 0 when every report in reports.json has its stored file."""
import sys

from .store import export_path, titles


def main():
    missing = [title for title in titles() if not export_path(title).exists()]
    for title in missing:
        print(f"no file for report {title!r}: expected {export_path(title).name}")
    print(f"{len(titles()) - len(missing)} of {len(titles())} reports have a file")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
