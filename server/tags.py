"""Tag league data: physical tag order, registered tag radios, courses/layouts,
events and attendance, and no-show drops. No radio or web code here.

Rules (from the league):
- The tag number is the primary rank. Tags change hands at in-person challenges:
  the winner takes the lower number, the loser takes the winner's old number.
- Placement on each course layout is the secondary rank: lowest round per
  player per layout in the current month (the site's existing season rule).
- A holder who misses `miss_limit` events in a row (counted from when they got
  their tag) gets a PENDING drop. Nothing moves until an administrator applies it.
- A radio is trusted only through its registered public key, never its display name.
"""

import json
import re
from collections import OrderedDict

from accounts import transaction, utc_now

VERSION = 5
HEX = re.compile(r"[0-9a-f]{12,64}")
DEFAULT_SETTINGS = {"miss_limit": "3", "drop_places": "1", "rank_version": "0"}

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS courses (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS layouts (
        id INTEGER PRIMARY KEY,
        course_id INTEGER NOT NULL REFERENCES courses(id),
        name TEXT NOT NULL COLLATE NOCASE,
        short TEXT NOT NULL,
        holes INTEGER,
        par INTEGER,
        is_default INTEGER NOT NULL DEFAULT 0 CHECK(is_default IN (0, 1)),
        created_at TEXT NOT NULL,
        UNIQUE(course_id, name))""",
    """CREATE TABLE IF NOT EXISTS tag_holders (
        tag INTEGER PRIMARY KEY CHECK(tag > 0),
        player_name TEXT NOT NULL UNIQUE,
        since TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS tag_history (
        id INTEGER PRIMARY KEY,
        ts TEXT NOT NULL,
        kind TEXT NOT NULL,
        details TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS tag_radios (
        pubkey TEXT PRIMARY KEY,
        player_name TEXT NOT NULL,
        label TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
        registered_at TEXT NOT NULL,
        last_seen TEXT,
        sent_version INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS tag_claims (
        id INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL,
        winner_name TEXT NOT NULL,
        winner_tag INTEGER NOT NULL,
        loser_name TEXT NOT NULL,
        loser_tag INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending', 'accepted', 'rejected', 'expired', 'stale')),
        resolved_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS tag_events (
        id INTEGER PRIMARY KEY,
        day TEXT NOT NULL,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS tag_attendance (
        event_id INTEGER NOT NULL REFERENCES tag_events(id),
        player_name TEXT NOT NULL,
        PRIMARY KEY(event_id, player_name))""",
    """CREATE TABLE IF NOT EXISTS tag_drops (
        id INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL,
        player_name TEXT NOT NULL,
        tag INTEGER NOT NULL,
        missed INTEGER NOT NULL,
        last_event_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending', 'applied', 'dismissed')),
        resolved_at TEXT,
        UNIQUE(player_name, last_event_id))""",
    """CREATE TABLE IF NOT EXISTS tag_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS tag_outbox (
        id INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL,
        pubkey TEXT NOT NULL,
        text TEXT NOT NULL,
        kind TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending', 'sent', 'acked', 'failed')),
        attempts INTEGER NOT NULL DEFAULT 0,
        next_at REAL NOT NULL DEFAULT 0,
        done_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS idx_tag_outbox_status ON tag_outbox(status, next_at, id)",
    """CREATE TABLE IF NOT EXISTS tag_onboarding (
        id INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL,
        pubkey TEXT NOT NULL,
        player_name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending', 'approved', 'rejected')),
        resolved_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS tag_link_codes (
        code TEXT PRIMARY KEY,
        pubkey TEXT NOT NULL,
        created_at TEXT NOT NULL,
        used_at TEXT)""",
]


# ---------------------------------------------------------------- setup

def initialize(database):
    with transaction(database) as con:
        versions = {row[0] for row in con.execute("SELECT version FROM app_migrations")}
        if not {1, 2}.issubset(versions):
            raise RuntimeError("Season and account migrations are required.")
        for statement in SCHEMA:
            con.execute(statement)
        columns = {row[1] for row in con.execute("PRAGMA table_info(scores)")}
        if "layout" not in columns:   # additive: old rows stay NULL = course default
            con.execute("ALTER TABLE scores ADD COLUMN layout TEXT")
        for key, value in DEFAULT_SETTINGS.items():
            con.execute("INSERT OR IGNORE INTO tag_settings(key, value) VALUES (?, ?)", (key, value))
        con.execute("INSERT OR IGNORE INTO app_migrations(version, applied_at) VALUES (?, ?)",
                    (VERSION, utc_now()))


def setting(con, key):
    row = con.execute("SELECT value FROM tag_settings WHERE key=?", (key,)).fetchone()
    return int(row[0] if row else DEFAULT_SETTINGS[key])


def set_setting(con, key, value):
    if key not in ("miss_limit", "drop_places"):
        raise ValueError("Unknown setting.")
    value = int(value)
    if not 1 <= value <= 20:
        raise ValueError("Settings must be between 1 and 20.")
    con.execute("INSERT OR REPLACE INTO tag_settings(key, value) VALUES (?, ?)", (key, str(value)))
    history(con, "setting", key=key, value=value)


def bump_version(con):
    """Every change that can alter what a radio shows bumps the rank version."""
    version = setting(con, "rank_version") + 1
    con.execute("INSERT OR REPLACE INTO tag_settings(key, value) VALUES ('rank_version', ?)",
                (str(version),))
    return version


def history(con, kind, **details):
    con.execute("INSERT INTO tag_history(ts, kind, details) VALUES (?, ?, ?)",
                (utc_now(), kind, json.dumps(details, sort_keys=True)))


def clean_name(value, label="Name", limit=40):
    value = " ".join(str(value or "").split())
    if not value or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ValueError(f"{label} must be 1-{limit} printable characters.")
    return value


def player_name(con, value, label="Player"):
    """A player's name as the league already spells it. "josh" and "Josh" are the
    same player: reuse the spelling of the tag holder, a linked radio, or the
    most recent score, in that order; a new name is kept as typed."""
    name = clean_name(value, label)
    for sql in ("SELECT player_name FROM tag_holders WHERE player_name=? COLLATE NOCASE LIMIT 1",
                "SELECT player_name FROM tag_radios WHERE active=1 AND player_name=? COLLATE NOCASE "
                "ORDER BY registered_at DESC LIMIT 1",
                "SELECT name FROM scores WHERE name=? COLLATE NOCASE AND deleted_at IS NULL ORDER BY id DESC LIMIT 1"):
        row = con.execute(sql, (name,)).fetchone()
        if row:
            return row[0]
    return name


def clean_tag(value):
    try:
        tag = int(value)
    except (TypeError, ValueError):
        raise ValueError("Tag must be a whole number.") from None
    if not 1 <= tag <= 9999:
        raise ValueError("Tag must be between 1 and 9999.")
    return tag


# ---------------------------------------------------------------- courses

def add_course(con, name):
    name = clean_name(name, "Course name")
    con.execute("INSERT INTO courses(name, created_at) VALUES (?, ?)", (name, utc_now()))
    history(con, "course_added", course=name)
    bump_version(con)


def add_layout(con, course_id, name, short, holes=None, par=None, default=False):
    name = clean_name(name, "Layout name")
    short = clean_name(short, "Short label", 12)
    course = con.execute("SELECT name FROM courses WHERE id=?", (course_id,)).fetchone()
    if course is None:
        raise ValueError("Course not found.")
    holes = int(holes) if holes not in (None, "") else None
    par = int(par) if par not in (None, "") else None
    first = con.execute("SELECT 1 FROM layouts WHERE course_id=?", (course_id,)).fetchone() is None
    con.execute("INSERT INTO layouts(course_id, name, short, holes, par, is_default, created_at) "
                "VALUES (?, ?, ?, ?, ?, 0, ?)", (course_id, name, short, holes, par, utc_now()))
    layout_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
    if default or first:
        set_default_layout(con, layout_id)
    history(con, "layout_added", course=course[0], layout=name)
    bump_version(con)


def set_default_layout(con, layout_id):
    row = con.execute("SELECT course_id FROM layouts WHERE id=?", (layout_id,)).fetchone()
    if row is None:
        raise ValueError("Layout not found.")
    con.execute("UPDATE layouts SET is_default=(id=?) WHERE course_id=?", (layout_id, row[0]))


def courses(con):
    out = OrderedDict()
    for c in con.execute("SELECT id, name FROM courses ORDER BY name COLLATE NOCASE"):
        out[c["id"]] = {"id": c["id"], "name": c["name"], "layouts": [dict(r) for r in con.execute(
            "SELECT id, name, short, holes, par, is_default FROM layouts WHERE course_id=? "
            "ORDER BY is_default DESC, name COLLATE NOCASE", (c["id"],))]}
    return out


def resolve_layout(con, course_text, layout_text=None):
    """Map a submitted course (+ optional layout) to (course name, layout name).
    Unknown courses keep the submitted text with no layout, as before."""
    course = con.execute("SELECT id, name FROM courses WHERE name=? COLLATE NOCASE",
                         (course_text,)).fetchone()
    if course is None:
        return course_text, None
    if layout_text:
        row = con.execute("SELECT name FROM layouts WHERE course_id=? AND (name=? COLLATE NOCASE "
                          "OR short=? COLLATE NOCASE)", (course["id"], layout_text, layout_text)).fetchone()
        if row is None:
            raise ValueError(f"Unknown layout for {course['name']}: {layout_text}")
        return course["name"], row[0]
    row = con.execute("SELECT name FROM layouts WHERE course_id=? AND is_default=1",
                      (course["id"],)).fetchone()
    return course["name"], row[0] if row else None


def layout_boards(con, month):
    """Lowest round per player per (course, layout) this month, competition ranked.
    Rounds without a layout count toward the course's default layout."""
    rows = con.execute(
        """
        SELECT s.course AS course, COALESCE(s.layout, d.name) AS layout,
               COALESCE(ls.short, d.short) AS short, s.name AS name,
               MIN(s.score) AS best, COUNT(*) AS rounds
        FROM scores AS s
        LEFT JOIN courses AS c ON c.name = s.course COLLATE NOCASE
        LEFT JOIN layouts AS d ON d.course_id = c.id AND d.is_default = 1
        LEFT JOIN layouts AS ls ON ls.course_id = c.id AND ls.name = s.layout COLLATE NOCASE
        WHERE s.season = ? AND s.deleted_at IS NULL
        GROUP BY s.course COLLATE NOCASE, COALESCE(s.layout, d.name) COLLATE NOCASE, s.name COLLATE NOCASE
        ORDER BY s.course COLLATE NOCASE, layout, best, s.name COLLATE NOCASE
        """, (month,)).fetchall()
    boards = OrderedDict()
    for r in rows:
        boards.setdefault((r["course"], r["layout"], r["short"]), []).append(dict(r))
    for entries in boards.values():
        rank, previous = 0, None
        for position, e in enumerate(entries, 1):
            if position == 1 or e["best"] != previous:
                rank = position
            e["rank"], previous = rank, e["best"]
    return boards


# ---------------------------------------------------------------- tags

def tag_order(con):
    return [dict(r) for r in con.execute("SELECT tag, player_name, since FROM tag_holders ORDER BY tag")]


def recent_changes(con, limit=10):
    """Public list of tag moves (swaps and no-show drops), newest first."""
    out = []
    for r in con.execute("SELECT ts, kind, details FROM tag_history WHERE kind IN ('swap', 'drop_applied') "
                         "ORDER BY id DESC LIMIT ?", (limit,)):
        d = json.loads(r["details"])
        if r["kind"] == "swap":
            text = f"{d['winner']} took #{d['winner_tag']} from {d['loser']} (now #{d['loser_tag']})"
        else:
            text = f"{d['player']} moved #{d['from_tag']} to #{d['to_tag']} (missed events)"
        out.append({"day": r["ts"][:10], "text": text})
    return out


def upcoming_events(con, today, limit=5):
    return [dict(r) for r in con.execute("SELECT day, name FROM tag_events WHERE day >= ? ORDER BY day, id LIMIT ?",
                                         (today, limit))]


def tag_of(con, player):
    row = con.execute("SELECT tag FROM tag_holders WHERE player_name=?", (player,)).fetchone()
    return row[0] if row else None


def holder_of(con, tag):
    row = con.execute("SELECT player_name FROM tag_holders WHERE tag=?", (tag,)).fetchone()
    return row[0] if row else None


def assign_tag(con, player, tag):
    """Admin: give a free tag to a player (moving them off any tag they held)."""
    player, tag = player_name(con, player), clean_tag(tag)
    current = holder_of(con, tag)
    if current is not None and current != player:
        raise ValueError(f"Tag {tag} is held by {current}. Remove it first or record a challenge.")
    con.execute("DELETE FROM tag_holders WHERE player_name=?", (player,))
    con.execute("INSERT INTO tag_holders(tag, player_name, since) VALUES (?, ?, ?)", (tag, player, utc_now()))
    history(con, "assign", player=player, tag=tag)
    bump_version(con)


def remove_tag(con, tag):
    tag = clean_tag(tag)
    player = holder_of(con, tag)
    if player is None:
        raise ValueError(f"Nobody holds tag {tag}.")
    con.execute("DELETE FROM tag_holders WHERE tag=?", (tag,))
    history(con, "remove", player=player, tag=tag)
    bump_version(con)


def _move(con, moves):
    """Apply {player: new_tag} inside the caller's transaction (tags are UNIQUE,
    so take the moving holders out first, then put them back on their new tags)."""
    con.executemany("DELETE FROM tag_holders WHERE player_name=?", [(p,) for p in moves])
    now = utc_now()
    con.executemany("INSERT INTO tag_holders(tag, player_name, since) VALUES (?, ?, ?)",
                    [(tag, player, now) for player, tag in moves.items()])


def challenge_result(con, winner, loser):
    """Winner beat loser in person. Winner ends with the lower number of the two."""
    w, lo = tag_of(con, winner), tag_of(con, loser)
    if w is None or lo is None:
        raise ValueError("Both players must hold a tag.")
    if winner == loser:
        raise ValueError("A player cannot challenge themselves.")
    if w < lo:
        history(con, "challenge_kept", winner=winner, loser=loser, winner_tag=w, loser_tag=lo)
        return False          # winner already had the better tag: nothing moves
    _move(con, {winner: lo, loser: w})
    history(con, "swap", winner=winner, loser=loser, winner_tag=lo, loser_tag=w)
    bump_version(con)
    return True


# ---------------------------------------------------------------- radios

def clean_key(value):
    key = str(value or "").strip().lower()
    if not HEX.fullmatch(key) or len(key) % 2:
        raise ValueError("Radio key must be 12-64 hex characters (a public key or its prefix).")
    return key


def register_radio(con, pubkey, player, label=""):
    key, player = clean_key(pubkey), player_name(con, player)
    label = " ".join(str(label or "").split())[:30]
    clash = con.execute("SELECT pubkey FROM tag_radios WHERE active=1 AND "
                        "(substr(pubkey, 1, length(?))=? OR substr(?, 1, length(pubkey))=pubkey)",
                        (key, key, key)).fetchone()
    if clash is not None:
        raise ValueError("A registered radio already matches that key.")
    con.execute("INSERT OR REPLACE INTO tag_radios(pubkey, player_name, label, active, registered_at) "
                "VALUES (?, ?, ?, 1, ?)", (key, player, label, utc_now()))
    history(con, "radio_registered", player=player, key=key[:12], label=label)


def retire_radio(con, pubkey):
    con.execute("UPDATE tag_radios SET active=0 WHERE pubkey=?", (pubkey,))
    history(con, "radio_retired", key=pubkey[:12])


def radio_player(con, sender_prefix):
    """Player for a sender, matched on the public-key prefix the radio reports."""
    prefix = str(sender_prefix or "").lower()
    if not HEX.fullmatch(prefix):
        return None
    row = con.execute("SELECT player_name FROM tag_radios WHERE active=1 AND "
                      "(substr(pubkey, 1, length(?))=? OR substr(?, 1, length(pubkey))=pubkey)",
                      (prefix, prefix, prefix)).fetchone()
    return row[0] if row else None


LINK_MINUTES = 60


def link_code(con, pubkey):
    """One-time code a new radio receives by DM; entering it on the Start here
    page proves the person holds that radio. Reuses an unexpired code."""
    import secrets
    key = clean_key(pubkey)
    con.execute("DELETE FROM tag_link_codes WHERE created_at < datetime('now', ?)", (f"-{LINK_MINUTES} minutes",))
    row = con.execute("SELECT code FROM tag_link_codes WHERE pubkey=? AND used_at IS NULL", (key,)).fetchone()
    if row:
        return row[0]
    while True:
        code = f"{secrets.randbelow(1000000):06d}"
        if con.execute("SELECT 1 FROM tag_link_codes WHERE code=?", (code,)).fetchone() is None:
            break
    con.execute("INSERT INTO tag_link_codes(code, pubkey, created_at) VALUES (?, ?, datetime('now'))", (code, key))
    return code


def start_onboarding(con, code, name):
    """Public 'Start here' form: a valid code proves the person has that radio.
    Creates a PENDING request; an organizer approves it (nothing is automatic).
    Returns the radio key."""
    code = str(code or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        raise ValueError("The code is 6 digits.")
    name = player_name(con, name, "Your name")
    row = con.execute("SELECT pubkey FROM tag_link_codes WHERE code=? AND used_at IS NULL "
                      "AND created_at >= datetime('now', ?)", (code, f"-{LINK_MINUTES} minutes")).fetchone()
    if row is None:
        raise ValueError("That code is wrong or has expired. Send DG HELLO again for a new one.")
    key = row[0]
    con.execute("UPDATE tag_link_codes SET used_at=datetime('now') WHERE code=?", (code,))
    con.execute("UPDATE tag_onboarding SET status='rejected', resolved_at=? WHERE pubkey=? AND status='pending'",
                (utc_now(), key))          # newest request for a radio replaces older ones
    con.execute("INSERT INTO tag_onboarding(created_at, pubkey, player_name) VALUES (?, ?, ?)",
                (utc_now(), key, name))
    history(con, "onboarding_request", key=key[:12], name=name)
    return key


def pending_onboarding(con):
    return [dict(r) for r in con.execute("SELECT * FROM tag_onboarding WHERE status='pending' ORDER BY id")]


def resolve_onboarding(con, request_id, approve, player=None):
    """Approve (register the radio to `player`, default the name they typed) or reject."""
    row = con.execute("SELECT * FROM tag_onboarding WHERE id=? AND status='pending'", (request_id,)).fetchone()
    if row is None:
        raise ValueError("That request is no longer pending.")
    if approve:
        player = player_name(con, player or row["player_name"])
        con.execute("UPDATE tag_radios SET active=0 WHERE pubkey=?", (row["pubkey"],))
        register_radio(con, row["pubkey"], player, "start here")
    con.execute("UPDATE tag_onboarding SET status=?, resolved_at=? WHERE id=?",
                ("approved" if approve else "rejected", utc_now(), request_id))
    history(con, "onboarding_" + ("approved" if approve else "rejected"), key=row["pubkey"][:12],
            player=player or row["player_name"])
    return dict(row)


# ---------------------------------------------------------------- events, drops

def add_event(con, day, name):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(day or "")):
        raise ValueError("Event date must be YYYY-MM-DD.")
    con.execute("INSERT INTO tag_events(day, name, created_at) VALUES (?, ?, ?)",
                (day, clean_name(name, "Event name"), utc_now()))
    history(con, "event_added", day=day, name=name)


def set_attendance(con, event_id, players):
    if con.execute("SELECT 1 FROM tag_events WHERE id=?", (event_id,)).fetchone() is None:
        raise ValueError("Event not found.")
    con.execute("DELETE FROM tag_attendance WHERE event_id=?", (event_id,))
    con.executemany("INSERT INTO tag_attendance(event_id, player_name) VALUES (?, ?)",
                    [(event_id, n) for n in {player_name(con, p) for p in players}])
    history(con, "attendance", event_id=event_id, count=len(set(players)))


def missed_streak(con, player, since):
    """Events in a row (newest first) the player missed, counting only events on
    or after the day they got their current tag."""
    streak, last = 0, None
    for event in con.execute("SELECT id, day FROM tag_events WHERE day >= substr(?, 1, 10) "
                             "ORDER BY day DESC, id DESC", (since,)):
        came = con.execute("SELECT 1 FROM tag_attendance WHERE event_id=? AND player_name=?",
                           (event["id"], player)).fetchone()
        if came:
            break
        streak += 1
        last = last or event["id"]
    return streak, last


def review_drops(con):
    """Create PENDING drops for holders at or over the miss limit. Returns new ones."""
    limit, created = setting(con, "miss_limit"), []
    for h in tag_order(con):
        streak, last = missed_streak(con, h["player_name"], h["since"])
        if streak >= limit:
            cur = con.execute("INSERT OR IGNORE INTO tag_drops(created_at, player_name, tag, missed, "
                              "last_event_id) VALUES (?, ?, ?, ?, ?)",
                              (utc_now(), h["player_name"], h["tag"], streak, last))
            if cur.rowcount:
                created.append(h["player_name"])
    return created


def apply_drop(con, drop_id):
    """Move the holder down `drop_places` positions in the tag order; the holders
    they pass each move up one place (one physical tag exchange each)."""
    drop = con.execute("SELECT * FROM tag_drops WHERE id=? AND status='pending'", (drop_id,)).fetchone()
    if drop is None:
        raise ValueError("Pending drop not found.")
    order = tag_order(con)
    names = [h["player_name"] for h in order]
    if drop["player_name"] not in names:
        raise ValueError("That player no longer holds a tag.")
    tags = [h["tag"] for h in order]
    i = names.index(drop["player_name"])
    j = min(len(names) - 1, i + setting(con, "drop_places"))
    new_names = names[:i] + names[i + 1:j + 1] + [names[i]] + names[j + 1:]
    _move(con, {n: t for n, t in zip(new_names, tags, strict=True) if n in names[i:j + 1]})
    con.execute("UPDATE tag_drops SET status='applied', resolved_at=? WHERE id=?", (utc_now(), drop_id))
    history(con, "drop_applied", player=drop["player_name"], from_tag=tags[i], to_tag=tags[j])
    bump_version(con)


def dismiss_drop(con, drop_id):
    cur = con.execute("UPDATE tag_drops SET status='dismissed', resolved_at=? WHERE id=? AND status='pending'",
                      (utc_now(), drop_id))
    if not cur.rowcount:
        raise ValueError("Pending drop not found.")
    history(con, "drop_dismissed", drop_id=drop_id)


# ---------------------------------------------------------------- claims (radio or admin)

CLAIM_HOURS = 24


def expire_claims(con):
    con.execute("UPDATE tag_claims SET status='expired', resolved_at=? WHERE status='pending' "
                "AND created_at < datetime('now', ?)", (utc_now(), f"-{CLAIM_HOURS} hours"))


def create_claim(con, winner, loser_tag):
    """Winner says they beat the holder of loser_tag. Returns (claim_id, loser_name)."""
    expire_claims(con)
    loser_tag = clean_tag(loser_tag)
    winner_tag = tag_of(con, winner)
    if winner_tag is None:
        raise ValueError("You need a tag to make a claim.")
    loser = holder_of(con, loser_tag)
    if loser is None:
        raise ValueError(f"Nobody holds #{loser_tag}.")
    if loser == winner:
        raise ValueError("That is your own tag.")
    if loser_tag >= winner_tag:
        raise ValueError(f"#{loser_tag} is not lower than your #{winner_tag}.")
    row = con.execute("SELECT id FROM tag_claims WHERE status='pending' AND winner_name=? AND loser_tag=?",
                      (winner, loser_tag)).fetchone()
    if row:
        return row[0], loser
    con.execute("INSERT INTO tag_claims(created_at, winner_name, winner_tag, loser_name, loser_tag) "
                "VALUES (datetime('now'), ?, ?, ?, ?)", (winner, winner_tag, loser, loser_tag))
    history(con, "claim", winner=winner, winner_tag=winner_tag, loser=loser, loser_tag=loser_tag)
    return con.execute("SELECT last_insert_rowid()").fetchone()[0], loser


def pending_claims(con):
    expire_claims(con)
    return [dict(r) for r in con.execute("SELECT * FROM tag_claims WHERE status='pending' ORDER BY id")]


def resolve_claim(con, claim_id, accept, by):
    """Accept (swap tags) or reject a pending claim. Returns the claim row as a dict.
    A claim whose tags changed since it was made is marked stale instead."""
    expire_claims(con)
    claim = con.execute("SELECT * FROM tag_claims WHERE id=? AND status='pending'", (claim_id,)).fetchone()
    if claim is None:
        raise ValueError("No pending claim (it may have expired after 24 hours).")
    claim = dict(claim)
    if accept and (tag_of(con, claim["winner_name"]) != claim["winner_tag"]
                   or tag_of(con, claim["loser_name"]) != claim["loser_tag"]):
        status = "stale"
    else:
        status = "accepted" if accept else "rejected"
    con.execute("UPDATE tag_claims SET status=?, resolved_at=? WHERE id=?", (status, utc_now(), claim_id))
    history(con, "claim_" + status, claim_id=claim_id, by=by)
    if status == "accepted":
        challenge_result(con, claim["winner_name"], claim["loser_name"])
    claim["status"] = status
    return claim


# ---------------------------------------------------------------- what a radio shows

def rank_summary(con, player, month, limit=4):
    """The numbers one radio shows: tag, and placement on each layout played this month."""
    places = []
    for (course, layout, short), entries in layout_boards(con, month).items():
        for e in entries:
            if e["name"].casefold() == player.casefold():
                label = f"{course} {short}" if short else course
                places.append((e["rank"], label[:18], len(entries)))
    places.sort()
    return {"player": player, "tag": tag_of(con, player), "version": setting(con, "rank_version"),
            "places": places[:limit]}


def next_event(con, today):
    """Soonest event on or after today (YYYY-MM-DD), as 'MM-DD name' for the radio."""
    row = con.execute("SELECT day, name FROM tag_events WHERE day >= ? ORDER BY day, id LIMIT 1",
                      (today,)).fetchone()
    return f"{row['day'][5:]} {row['name'][:16]}" if row else None


def rank_line(summary, event=None, budget=140):
    """Compact radio text, at most `budget` bytes:
    DG1;V=12;T=7;E=12-06 Tag night;R=Plaza L:3/11,Mooney:1/8
    Placements are dropped from the end if it would not fit; tag and event never are."""
    clean = lambda v: str(v).replace(",", " ").replace(";", " ")
    head = f"DG1;V={summary['version']};T={summary['tag'] or '-'}"
    if event:
        head += f";E={clean(event)}"
    places = [f"{clean(label)}:{rank}/{n}" for rank, label, n in summary["places"]]
    while places:
        line = head + ";R=" + ",".join(places)
        if len(line.encode()) <= budget:
            return line
        places.pop()
    return head[:budget]
