"""Run the tag league tests.

    python3 server/tests/run_tests.py

Runs on its own in this repository: where the league app's own modules
(accounts, mesh_adapter) can't be imported, the small stand-ins in tests/stubs/
are used. test_tags_web.py needs the whole league website (its app, templates
and asset files), so it is run from the league app, not here.
"""

import importlib
import importlib.util
import sys
import traceback
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SERVER = TESTS.parent


def setup_path():
    for path in (str(SERVER), str(TESTS)):
        if path not in sys.path:
            sys.path.insert(0, path)
    missing = [m for m in ("accounts", "mesh_adapter") if importlib.util.find_spec(m) is None]
    if missing:
        sys.path.append(str(TESTS / "stubs"))      # last: a real module always wins
        print(f"Using test stand-ins for: {', '.join(missing)}")


def run(name):
    print(f"--- {name}")
    try:
        importlib.import_module(name).main()
        return True
    except SystemExit as exc:                       # the tests stop with SystemExit("FAIL: ...")
        print(exc)
    except Exception:  # noqa: BLE001 - report every failure, then keep going
        traceback.print_exc()
    return False


def main():
    sys.stdout.reconfigure(line_buffering=True)     # keep prints and tracebacks in order
    setup_path()
    names = ["test_tags", "test_tag_radio"]
    print("SKIP: test_tags_web (runs inside the full league website only)")
    failed = [n for n in names if not run(n)]
    print()
    print("FAILED: " + ", ".join(failed) if failed else f"ALL {len(names)} TEST FILES PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
