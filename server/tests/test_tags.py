"""Tag league logic on a temporary database only."""

import sqlite3
import tempfile
from pathlib import Path

import accounts
import tags

PASSED = []


def check(ok, message):
    if not ok:
        raise SystemExit("FAIL: " + message)


def fresh_db():
    path = Path(tempfile.mkdtemp()) / "scores.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE scores (id INTEGER PRIMARY KEY, ts TEXT, name TEXT, course TEXT, "
                "score INTEGER, raw TEXT, season TEXT, deleted_at TEXT, deleted_by TEXT)")
    con.execute("CREATE TABLE app_migrations (version INTEGER PRIMARY KEY, applied_at TEXT)")
    con.executemany("INSERT INTO app_migrations VALUES (?, 'x')", [(1,), (2,)])
    con.commit()
    con.close()
    accounts.initialize(path)
    tags.initialize(path)
    tags.initialize(path)    # idempotent
    return path


def score(con, name, course, strokes, layout=None, month="2026-11"):
    con.execute("INSERT INTO scores(ts, name, course, score, raw, season, layout) VALUES "
                "('2026-11-20T00:00:00+00:00', ?, ?, ?, 'raw', ?, ?)", (name, course, strokes, month, layout))


def main():
    db = fresh_db()
    with accounts.transaction(db) as con:
        check(tags.setting(con, "miss_limit") == 3, "Default miss limit")
        cols = {r[1] for r in con.execute("PRAGMA table_info(scores)")}
        check("layout" in cols, "Layout column added")

        # Courses and layouts; first layout becomes the default.
        tags.add_course(con, "Plaza Park")
        cid = con.execute("SELECT id FROM courses").fetchone()[0]
        tags.add_layout(con, cid, "Short", "S", 18, 54)
        tags.add_layout(con, cid, "Long", "L", 18, 60)
        check(tags.resolve_layout(con, "plaza park") == ("Plaza Park", "Short"), "Default layout")
        check(tags.resolve_layout(con, "Plaza Park", "l") == ("Plaza Park", "Long"), "Layout by short name")
        check(tags.resolve_layout(con, "Unknown Course") == ("Unknown Course", None), "Unknown course kept")
        try:
            tags.resolve_layout(con, "Plaza Park", "Nope")
            check(False, "Unknown layout accepted")
        except ValueError:
            pass
        PASSED.append("courses and layouts")

        # Layout boards: old rows without layout count toward the default layout.
        score(con, "Ann", "Plaza Park", 50)              # -> Short
        score(con, "Bob", "Plaza Park", 52, "Short")
        score(con, "Bob", "Plaza Park", 49, "Short")
        score(con, "Cat", "Plaza Park", 58, "Long")
        score(con, "Ann", "Plaza Park", 61, "Long")
        score(con, "Ann", "Mooney", 44)                  # unknown course: own board
        boards = tags.layout_boards(con, "2026-11")
        short = boards[("Plaza Park", "Short", "S")]
        check([(e["name"], e["rank"], e["best"]) for e in short] == [("Bob", 1, 49), ("Ann", 2, 50)], "Short board")
        check([e["name"] for e in boards[("Plaza Park", "Long", "L")]] == ["Cat", "Ann"], "Long board")
        check(("Mooney", None, None) in boards, "Unknown course board")
        PASSED.append("layout boards")

        # Tags and challenges.
        tags.assign_tag(con, "Ann", 1)
        tags.assign_tag(con, "Bob", 2)
        tags.assign_tag(con, "Cat", 3)
        try:
            tags.assign_tag(con, "Dan", 2)
            check(False, "Took an occupied tag")
        except ValueError:
            pass
        v = tags.setting(con, "rank_version")
        check(tags.challenge_result(con, "Cat", "Ann"), "Swap reported")
        check(tags.tag_of(con, "Cat") == 1 and tags.tag_of(con, "Ann") == 3, "Winner takes lower tag")
        check(tags.setting(con, "rank_version") == v + 1, "Version bumped on swap")
        check(not tags.challenge_result(con, "Cat", "Bob"), "Better tag holder keeps tag")
        check(tags.tag_of(con, "Cat") == 1, "No move when winner already lower")
        PASSED.append("tag swaps")

        # Radios: matched by key prefix, never by name.
        key = "a1b2c3d4e5f6" + "0" * 52
        tags.register_radio(con, key, "Cat", "Heltec")
        check(tags.radio_player(con, "a1b2c3d4e5f6") == "Cat", "Prefix match")
        check(tags.radio_player(con, "ffffffffffff") is None, "Unknown radio")
        check(tags.radio_player(con, "Cat") is None, "Name is not a key")
        try:
            tags.register_radio(con, "a1b2c3d4e5f6", "Bob")
            check(False, "Duplicate key accepted")
        except ValueError:
            pass
        PASSED.append("radio registration")

        # What a radio shows.
        s = tags.rank_summary(con, "Ann", "2026-11")
        check(s["tag"] == 3 and (2, "Plaza Park S", 2) in s["places"] and s["places"][0] == (1, "Mooney", 1),
              f"Summary {s}")
        line = tags.rank_line(s)
        check(line.startswith(f"DG1;V={s['version']};T=3;R=") and "Plaza Park S:2/2" in line, line)
        check(len(line.encode()) <= 140, "Line too long")
        PASSED.append("rank line")

        # Events and drops: Cat (tag 1) misses 3 in a row -> pending, admin applies.
        for day in ("2099-01-01", "2099-01-08", "2099-01-15"):
            tags.add_event(con, day, "Weekly")
        ids = [r[0] for r in con.execute("SELECT id FROM tag_events ORDER BY day")]
        for i in ids:
            tags.set_attendance(con, i, ["Ann", "Bob"])
        created = tags.review_drops(con)
        check(created == ["Cat"], f"Pending drop {created}")
        check(tags.review_drops(con) == [], "No duplicate drop")
        check(tags.tag_of(con, "Cat") == 1, "Nothing moves before approval")
        drop = con.execute("SELECT id FROM tag_drops WHERE status='pending'").fetchone()[0]
        tags.apply_drop(con, drop)
        order = [(h["tag"], h["player_name"]) for h in tags.tag_order(con)]
        check(order == [(1, "Bob"), (2, "Cat"), (3, "Ann")], f"Drop one place {order}")
        con.execute("UPDATE tag_settings SET value='5' WHERE key='drop_places'")
        PASSED.append("no-show drops")

        # Same player, different capitals: one spelling everywhere.
        tags.assign_tag(con, "josh", 88)
        check(tags.player_name(con, "JOSH") == "josh", "Case-insensitive name reuse")
        tags.register_radio(con, "b2" * 32, "Josh", "tracker")
        check(tags.radio_player(con, "b2b2b2b2b2b2") == "josh", "Radio registered under a second spelling")
        check(tags.rank_summary(con, tags.radio_player(con, "b2b2b2b2b2b2"), "2026-11")["tag"] == 88,
              "Radio does not see its tag")
        try:
            tags.assign_tag(con, "JOSH", 88)               # same player, same tag: fine
        except ValueError:
            check(False, "Same player with other capitals refused")
        check(tags.player_name(con, "New Person") == "New Person", "New name kept as typed")
        PASSED.append("names ignore capitals")

    print("ALL TAG CHECKS PASSED (" + ", ".join(PASSED) + ") - temporary files only.")


if __name__ == "__main__":
    main()
