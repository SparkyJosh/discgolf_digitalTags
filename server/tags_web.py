"""Administrator page for the tag league: tag order, challenges, tag radios,
courses/layouts, events/attendance, no-show drops and settings.

Every change is administrator-only, CSRF-checked (auth_site), done inside one
write transaction with the admin re-checked, and written to the audit log.
"""

import sqlite3
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import (
    abort,
    g,
    redirect,
    render_template_string,
    request,
    send_file,
    url_for,
)

import tag_radio
import tags
from accounts import audit, connect, transaction

QR_FILE = Path(__file__).resolve().parent / "appearance" / "listener-qr.svg"

PACIFIC = ZoneInfo("America/Los_Angeles")

PAGE = """
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tag league admin — Visalia Disc Golf</title>
<style>
body {font-family:system-ui,sans-serif;max-width:1000px;margin:auto;padding:20px;background:#f4f7f4;color:#223322}
a {color:#176139}
input,select,button {font:inherit;padding:6px;max-width:100%;box-sizing:border-box}
table {width:100%;border-collapse:collapse;background:white;margin:8px 0}
th,td {padding:8px;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}
th {background:#dcebdd}
section {margin:28px 0}
form.inline {display:inline-block;margin:2px}
.row {display:flex;flex-wrap:wrap;gap:8px;align-items:end;margin:8px 0}
.row label {display:flex;flex-direction:column;font-size:14px}
.notice {background:#fff4ce;padding:10px}
.error {color:#a00000;font-weight:600}
.ok {color:#176139;font-weight:600}
.scroll {overflow-x:auto}
.small {font-size:13px;color:#556655}
</style>
</head>
<body>
<nav><a href="{{ url_for('rankings') }}">Rankings</a> · <a href="{{ url_for('account_home') }}">My account</a></nav>
<h1>Tag league</h1>
{% if error %}<p class="error">{{ error }}</p>{% endif %}
{% if done %}<p class="ok">{{ done }}</p>{% endif %}
<p class="small">Rank version {{ version }} · radios fetch fresh numbers when this changes.</p>

<datalist id="players">{% for p in players %}<option value="{{ p }}">{% endfor %}</datalist>

<section>
<h2>Tag order</h2>
<div class="scroll"><table>
<tr><th>Tag</th><th>Player</th><th>Held since</th><th></th></tr>
{% for h in order %}
<tr><td>#{{ h.tag }}</td><td>{{ h.player_name }}</td><td>{{ h.since[:10] }}</td>
<td><form class="inline" method="post" action="{{ url_for('tag_admin_action', action='remove') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><input type="hidden" name="tag" value="{{ h.tag }}">
<button>Take tag back</button></form></td></tr>
{% else %}<tr><td colspan="4">No tags assigned yet.</td></tr>{% endfor %}
</table></div>
<form method="post" action="{{ url_for('tag_admin_action', action='assign') }}" class="row">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<label>Player<input name="player" list="players" required maxlength="40"></label>
<label>Tag number<input name="tag" type="number" min="1" max="9999" required></label>
<button>Give free tag</button></form>
<form method="post" action="{{ url_for('tag_admin_action', action='challenge') }}" class="row">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<label>Winner<input name="winner" list="players" required maxlength="40"></label>
<label>Beat<input name="loser" list="players" required maxlength="40"></label>
<button>Record challenge (winner takes lower tag)</button></form>
</section>

<section>
<h2>New radios waiting (Start here)</h2>
<p class="small">Someone sent DG HELLO, got a code and entered it with their name. Check the name matches how
they submit scores (fix it here if not), then approve. Their radio is told either way.</p>
<table>
<tr><th>Name they typed</th><th>Radio</th><th>When (UTC)</th><th></th></tr>
{% for o in onboarding %}
<tr><td>{{ o.player_name }}</td><td><code>{{ o.pubkey[:12] }}</code></td><td>{{ o.created_at[:16] }}</td><td>
<form class="inline" method="post" action="{{ url_for('tag_admin_action', action='onboard_approve') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><input type="hidden" name="id" value="{{ o.id }}">
<input name="player" value="{{ o.player_name }}" list="players" maxlength="40" size="14" aria-label="Player name">
<button>Approve</button></form>
<form class="inline" method="post" action="{{ url_for('tag_admin_action', action='onboard_reject') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><input type="hidden" name="id" value="{{ o.id }}">
<button>Reject</button></form></td></tr>
{% else %}<tr><td colspan="4">Nobody waiting.</td></tr>{% endfor %}
</table>
</section>

<section>
<h2>Pending tag claims</h2>
<p class="small">Claims sent from tag radios. The holder normally answers on their radio; you can settle one here
(for example when the holder has no tag radio). Claims expire after 24 hours.</p>
<table>
<tr><th>Winner</th><th>Claims</th><th>From</th><th>Made (UTC)</th><th></th></tr>
{% for c in claims %}
<tr><td>{{ c.winner_name }} (#{{ c.winner_tag }})</td><td>#{{ c.loser_tag }}</td><td>{{ c.loser_name }}</td>
<td>{{ c.created_at[:16] }}</td><td>
<form class="inline" method="post" action="{{ url_for('tag_admin_action', action='claim_accept') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><input type="hidden" name="id" value="{{ c.id }}">
<button>Confirm (swap tags)</button></form>
<form class="inline" method="post" action="{{ url_for('tag_admin_action', action='claim_reject') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><input type="hidden" name="id" value="{{ c.id }}">
<button>Reject</button></form></td></tr>
{% else %}<tr><td colspan="5">None pending.</td></tr>{% endfor %}
</table>
</section>

<section>
<h2>Pending no-show drops</h2>
<p class="small">A holder who misses {{ miss_limit }} events in a row (since getting their tag) is flagged here.
Applying moves them down {{ drop_places }} place(s); each player they pass moves up one.</p>
<form method="post" action="{{ url_for('tag_admin_action', action='review') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button>Check attendance now</button></form>
<table>
<tr><th>Player</th><th>Tag</th><th>Missed in a row</th><th></th></tr>
{% for d in drops %}
<tr><td>{{ d.player_name }}</td><td>#{{ d.tag }}</td><td>{{ d.missed }}</td><td>
<form class="inline" method="post" action="{{ url_for('tag_admin_action', action='drop_apply') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><input type="hidden" name="id" value="{{ d.id }}">
<button>Apply drop</button></form>
<form class="inline" method="post" action="{{ url_for('tag_admin_action', action='drop_dismiss') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><input type="hidden" name="id" value="{{ d.id }}">
<button>Excuse</button></form></td></tr>
{% else %}<tr><td colspan="4">None pending.</td></tr>{% endfor %}
</table>
</section>

<section>
<h2>Events and attendance</h2>
<form method="post" action="{{ url_for('tag_admin_action', action='event') }}" class="row">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<label>Date<input name="day" type="date" required value="{{ today }}"></label>
<label>Name<input name="name" required maxlength="40" value="Tag night"></label>
<button>Add event</button></form>
{% for e in events %}
<details {% if loop.first %}open{% endif %}><summary>{{ e.day }} — {{ e.name }} ({{ e.present|length }} attended)</summary>
<form method="post" action="{{ url_for('tag_admin_action', action='attendance') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><input type="hidden" name="id" value="{{ e.id }}">
<div class="row">{% for p in players %}<label style="flex-direction:row;gap:4px">
<input type="checkbox" name="present" value="{{ p }}" {% if p in e.present %}checked{% endif %}>{{ p }}</label>{% endfor %}</div>
<button>Save attendance</button></form></details>
{% else %}<p>No events yet.</p>{% endfor %}
</section>

<section>
<h2>Tag radios</h2>
<p class="notice">A radio speaks for a player only through its registered public key. A display name proves nothing.
Check the key against the person's own radio before registering it.</p>
<table>
<tr><th>Player</th><th>Label</th><th>Key</th><th>Last heard</th><th>Has version</th><th></th></tr>
{% for r in radios %}
<tr><td>{{ r.player_name }}</td><td>{{ r.label }}</td><td><code>{{ r.pubkey[:12] }}…</code></td>
<td>{{ (r.last_seen or 'never')[:16] }}</td><td>{{ r.sent_version }}</td><td>
<form class="inline" method="post" action="{{ url_for('tag_admin_action', action='radio_retire') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}"><input type="hidden" name="pubkey" value="{{ r.pubkey }}">
<button>Retire</button></form></td></tr>
{% else %}<tr><td colspan="6">No tag radios registered.</td></tr>{% endfor %}
</table>
<form method="post" action="{{ url_for('tag_admin_action', action='radio') }}" class="row">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<label>Public key (hex, 12+ chars)<input name="pubkey" required minlength="12" maxlength="64" pattern="[0-9a-fA-F]+"></label>
<label>Player<input name="player" list="players" required maxlength="40"></label>
<label>Label<input name="label" maxlength="30" placeholder="Heltec V2"></label>
<button>Register radio</button></form>
</section>

<section>
<h2>Courses and layouts</h2>
<p class="small">Scores sent as <code>/score Name | Course | Layout | 54</code> go to that layout; without a layout they go to the course's default.</p>
<table>
<tr><th>Course</th><th>Layouts (default first)</th></tr>
{% for c in courses.values() %}
<tr><td>{{ c.name }}</td><td>{% for l in c.layouts %}{{ l.name }} ({{ l.short }}{% if l.holes %}, {{ l.holes }} holes{% endif %}{% if l.par %}, par {{ l.par }}{% endif %}){% if l.is_default %} — default{% endif %}<br>{% else %}none yet{% endfor %}</td></tr>
{% else %}<tr><td colspan="2">No courses yet.</td></tr>{% endfor %}
</table>
<form method="post" action="{{ url_for('tag_admin_action', action='course') }}" class="row">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<label>Course name (as players type it)<input name="name" required maxlength="40" list="known_courses"></label>
<datalist id="known_courses">{% for c in known_courses %}<option value="{{ c }}">{% endfor %}</datalist>
<button>Add course</button></form>
{% if courses %}
<form method="post" action="{{ url_for('tag_admin_action', action='layout') }}" class="row">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<label>Course<select name="course_id">{% for c in courses.values() %}<option value="{{ c.id }}">{{ c.name }}</option>{% endfor %}</select></label>
<label>Layout name<input name="name" required maxlength="40" placeholder="Long tees"></label>
<label>Short label<input name="short" required maxlength="12" placeholder="L"></label>
<label>Holes<input name="holes" type="number" min="1" max="99"></label>
<label>Par<input name="par" type="number" min="1" max="999"></label>
<label style="flex-direction:row;gap:4px"><input type="checkbox" name="default" value="1">Default</label>
<button>Add layout</button></form>
{% endif %}
</section>

<section>
<h2>Settings</h2>
<form method="post" action="{{ url_for('tag_admin_action', action='settings') }}" class="row">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<label>Missed events before a drop is flagged<input name="miss_limit" type="number" min="1" max="20" value="{{ miss_limit }}"></label>
<label>Places dropped<input name="drop_places" type="number" min="1" max="20" value="{{ drop_places }}"></label>
<button>Save settings</button></form>
</section>

<section>
<h2>Recent history</h2>
<table>{% for h in history %}<tr><td>{{ h.ts[:16] }}</td><td>{{ h.kind }}</td><td class="small">{{ h.details }}</td></tr>
{% else %}<tr><td>Nothing yet.</td></tr>{% endfor %}</table>
</section>
</body>
</html>
"""

ACTIONS = {"onboard_approve", "onboard_reject", "claim_accept", "claim_reject", "assign", "remove", "challenge", "radio", "radio_retire", "course", "layout",
           "event", "attendance", "review", "drop_apply", "drop_dismiss", "settings"}


START_PAGE = """
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Start here — Visalia Disc Golf</title>
<style>
body {font-family:system-ui,sans-serif;max-width:720px;margin:auto;padding:20px;background:#f4f7f4;color:#223322}
a {color:#176139}
input,button {font:inherit;padding:10px;max-width:100%;box-sizing:border-box}
input[name=code] {font-size:28px;letter-spacing:6px;width:9ch;text-align:center}
label {display:block;margin:14px 0 4px;font-weight:600}
.error {color:#a00000;font-weight:600}
.ok {background:#e3f3e6;padding:12px;border-radius:8px}
.steps {display:flex;gap:24px;flex-wrap:wrap;align-items:flex-start}
.steps ol {flex:1 1 300px;margin:0;padding-left:22px}
.steps li {margin:8px 0}
.qr {flex:0 0 200px;background:#fff;padding:10px;border-radius:12px;text-align:center;font-size:13px}
.qr img {width:180px;height:180px;display:block}
code {background:#e7efe8;padding:1px 5px;border-radius:4px}
</style>
</head>
<body>
<h1>Start here</h1>
<div class="steps">
<ol>
<li>Install the MeshCore app and connect your MeshCore radio.</li>
<li>Join the channel <code>#visaliadiscgolf</code> (add it as a hashtag channel). That's where scores and chat go.</li>
<li>Scan the code to add the <strong>DiscGolfListener</strong> contact.</li>
<li>Send DiscGolfListener a direct message: <code>DG HELLO</code>. It replies with a 6-digit code.</li>
<li>Enter the code and your name below. An organizer approves your radio, then it can show your tag and rankings.</li>
</ol>
<div class="qr"><img src="{{ url_for('listener_qr') }}" width="180" height="180"
 alt="QR code that adds the DiscGolfListener contact in the MeshCore app">Scan in the MeshCore app</div>
</div>
{% if error %}<p class="error">{{ error }}</p>{% endif %}
{% if done %}
<p class="ok">Thanks, <strong>{{ done.name }}</strong>. Radio <code>{{ done.key }}</code> is waiting for an organizer
to approve it. Your radio gets a message when it's done.</p>
{% else %}
<form method="post" action="{{ url_for('start_here') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<label for="code">6-digit code from your radio</label>
<input id="code" name="code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required autocomplete="off">
<label for="name">Your name, as you submit scores</label>
<input id="name" name="name" required maxlength="40" autocomplete="name">
<p><button>Start</button></p>
</form>
{% endif %}
</body>
</html>
"""


PUBLIC_PAGE = """
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tags — Visalia Disc Golf</title>
<style>
body {font-family:system-ui,sans-serif;max-width:900px;margin:auto;padding:20px;background:#f4f7f4;color:#223322}
a {color:#176139}
table {width:100%;border-collapse:collapse;background:white;margin:8px 0}
th,td {padding:8px;border-bottom:1px solid #ddd;text-align:left}
th {background:#dcebdd}
td.num {font-variant-numeric:tabular-nums;font-weight:600}
section {margin:26px 0}
.boards {display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}
.boards h3 {margin:6px 0 0;font-size:17px}
.small {font-size:13px;color:#556655}
.months a {margin-right:8px}
</style>
</head>
<body>
<h1>Tags</h1>
<p>Your tag number is your league rank. Beat the holder of a lower tag in person and you take it.
New here? <a href="{{ url_for('start_form') }}">Start here</a>.</p>

<section>
<h2>Tag order</h2>
<table>
<tr><th>Tag</th><th>Player</th><th>Held since</th></tr>
{% for h in order %}
<tr><td class="num">#{{ h.tag }}</td><td>{{ h.player_name }}</td><td>{{ h.since[:10] }}</td></tr>
{% else %}<tr><td colspan="3">No tags handed out yet.</td></tr>{% endfor %}
</table>
</section>

<section>
<h2>Upcoming events</h2>
{% if events %}<ul>{% for e in events %}<li>{{ e.day }} — {{ e.name }}</li>{% endfor %}</ul>
{% else %}<p>No events scheduled yet.</p>{% endif %}
</section>

<section>
<h2>Layout boards · {{ month }}</h2>
<p class="small">Best round per player on each layout this month. Rounds without a layout count toward the course's
main layout.</p>
<p class="months small">{% for m in months %}<a href="{{ url_for('tags_public', month=m) }}">{{ m }}</a>{% endfor %}</p>
{% if boards %}
<div class="boards">
{% for (course, layout, short), entries in boards.items() %}
<div><h3>{{ course }}{% if layout %} · {{ layout }}{% endif %}</h3>
<table><tr><th>#</th><th>Player</th><th>Best</th><th>Rounds</th></tr>
{% for e in entries %}<tr><td>{{ e.rank }}</td><td>{{ e.name }}</td><td class="num">{{ e.best }}</td><td>{{ e.rounds }}</td></tr>{% endfor %}
</table></div>
{% endfor %}
</div>
{% else %}<p>No rounds this month yet.</p>{% endif %}
</section>

<section>
<h2>Recent tag changes</h2>
{% if changes %}<ul>{% for c in changes %}<li>{{ c.day }} — {{ c.text }}</li>{% endfor %}</ul>
{% else %}<p>No tag changes yet.</p>{% endif %}
</section>
</body>
</html>
"""


def install_tag_routes(app, database):
    tags.initialize(database)

    attempts = deque()
    limiter = threading.Lock()

    @app.get("/assets/listener-qr.svg")
    def listener_qr():
        return send_file(QR_FILE, mimetype="image/svg+xml", max_age=3600)

    @app.get("/tags/link")
    def tag_link_old():
        return redirect(url_for("start_here"), code=301)

    @app.get("/tags")
    def tags_public():
        from site_app import connect_readonly, current_month, valid_month
        month = request.args.get("month") or current_month()
        if not valid_month(month):
            abort(404)
        con = connect_readonly(database)
        try:
            months = [r[0] for r in con.execute("SELECT DISTINCT season FROM scores WHERE deleted_at IS NULL "
                                                "AND season IS NOT NULL ORDER BY season DESC LIMIT 6")]
            return render_template_string(
                PUBLIC_PAGE, month=month, months=months, order=tags.tag_order(con),
                events=tags.upcoming_events(con, datetime.now(PACIFIC).strftime("%Y-%m-%d")),
                boards=tags.layout_boards(con, month), changes=tags.recent_changes(con))
        finally:
            con.close()

    @app.get("/start")
    def start_form():
        return render_template_string(START_PAGE, error=None, done=None)

    @app.post("/start")
    def start_here():
        now = time.monotonic()
        with limiter:                       # 6-digit codes: slow down guessing
            while attempts and now - attempts[0] >= 300:
                attempts.popleft()
            if len(attempts) >= 20:
                return "Too many attempts. Please wait a few minutes.", 429, {"Retry-After": "300"}
            attempts.append(now)
        name = request.form.get("name", "")
        try:
            with transaction(database) as con:
                key = tags.start_onboarding(con, request.form.get("code"), name)
                tag_radio.queue(con, key, f"DG OK thanks {tags.clean_name(name)[:20]}: an organizer will approve "
                                          "this radio soon", "reply")
                audit(con, None, "tag_start_here", {"key": key[:12], "name": tags.clean_name(name)})
        except ValueError as exc:
            return render_template_string(START_PAGE, error=str(exc), done=None), 400
        return render_template_string(START_PAGE, error=None,
                                      done={"name": tags.clean_name(name), "key": key[:12]})

    def require_admin():
        if g.account is None or g.account["role"] != "admin":
            abort(403, description="Administrator access required.")

    def page(error=None, done=None, status=200):
        con = connect(database)
        try:
            players = sorted({r[0] for r in con.execute(
                "SELECT DISTINCT name FROM scores WHERE deleted_at IS NULL "
                "UNION SELECT player_name FROM tag_holders "
                "UNION SELECT player_name FROM tag_radios")}, key=str.casefold)
            events = []
            for e in con.execute("SELECT id, day, name FROM tag_events ORDER BY day DESC, id DESC LIMIT 12"):
                present = {r[0] for r in con.execute(
                    "SELECT player_name FROM tag_attendance WHERE event_id=?", (e["id"],))}
                events.append({**dict(e), "present": present})
            context = {
                "order": tags.tag_order(con), "players": players, "events": events,
                "radios": [dict(r) for r in con.execute(
                    "SELECT * FROM tag_radios WHERE active=1 ORDER BY player_name COLLATE NOCASE")],
                "drops": [dict(r) for r in con.execute(
                    "SELECT * FROM tag_drops WHERE status='pending' ORDER BY tag")],
                "courses": tags.courses(con),
                "claims": tags.pending_claims(con),
                "onboarding": tags.pending_onboarding(con),
                "known_courses": [r[0] for r in con.execute(
                    "SELECT DISTINCT course FROM scores WHERE deleted_at IS NULL "
                    "ORDER BY course COLLATE NOCASE")],
                "history": [dict(r) for r in con.execute(
                    "SELECT ts, kind, details FROM tag_history ORDER BY id DESC LIMIT 25")],
                "miss_limit": tags.setting(con, "miss_limit"),
                "drop_places": tags.setting(con, "drop_places"),
                "version": tags.setting(con, "rank_version"),
            }
        finally:
            con.close()
        today = datetime.now(PACIFIC).strftime("%Y-%m-%d")
        return render_template_string(PAGE, error=error, done=done, today=today, **context), status

    @app.get("/admin/tags")
    def tag_admin():
        require_admin()
        return page(done=request.args.get("done"))

    @app.post("/admin/tags/<action>")
    def tag_admin_action(action):
        require_admin()
        if action not in ACTIONS:
            abort(404)
        f = request.form
        try:
            with transaction(database) as con:
                admin = con.execute("SELECT 1 FROM accounts WHERE id=? AND role='admin' AND active=1",
                                    (g.account["id"],)).fetchone()
                if admin is None:
                    abort(403)
                message = run(con, action, f)
                audit(con, g.account["id"], "tag_" + action,
                      {k: v for k, v in f.items() if k != "csrf_token"} | {"present": f.getlist("present")})
        except ValueError as exc:
            return page(error=str(exc), status=400)
        except sqlite3.IntegrityError:
            return page(error="That conflicts with an existing entry.", status=409)
        return redirect(url_for("tag_admin", done=message), code=303)


def run(con, action, f):
    if action == "assign":
        tags.assign_tag(con, f.get("player"), f.get("tag"))
        return "Tag assigned."
    if action == "remove":
        tags.remove_tag(con, f.get("tag"))
        return "Tag taken back."
    if action == "challenge":
        moved = tags.challenge_result(con, tags.player_name(con, f.get("winner")), tags.player_name(con, f.get("loser")))
        return "Tags swapped." if moved else "Winner already held the lower tag: no change."
    if action == "radio":
        tags.register_radio(con, f.get("pubkey"), f.get("player"), f.get("label"))
        return "Radio registered."
    if action == "radio_retire":
        key = tags.clean_key(f.get("pubkey"))
        tags.retire_radio(con, key)
        tag_radio.queue(con, key, "DG OFF this radio was removed from the league", "reply")
        return "Radio retired. It gets a message clearing its tag."
    if action == "course":
        tags.add_course(con, f.get("name"))
        return "Course added."
    if action == "layout":
        tags.add_layout(con, int(f.get("course_id", 0)), f.get("name"), f.get("short"),
                        f.get("holes"), f.get("par"), f.get("default") == "1")
        return "Layout added."
    if action == "event":
        tags.add_event(con, f.get("day"), f.get("name"))
        return "Event added."
    if action == "attendance":
        tags.set_attendance(con, int(f.get("id", 0)), f.getlist("present"))
        created = tags.review_drops(con)
        return "Attendance saved." + (f" Flagged: {', '.join(created)}." if created else "")
    if action == "review":
        created = tags.review_drops(con)
        return f"Flagged: {', '.join(created)}." if created else "No new drops."
    if action in ("onboard_approve", "onboard_reject"):
        approve = action == "onboard_approve"
        row = tags.resolve_onboarding(con, int(f.get("id", 0)), approve, f.get("player"))
        player = tags.player_name(con, f.get("player") or row["player_name"])
        tag_radio.queue(con, row["pubkey"], f"DG OK welcome {player[:20]}: this radio is approved" if approve
                        else "DG ERR this radio was not approved; ask an organizer", "reply")
        return "Radio approved; its numbers go out shortly." if approve else "Request rejected."
    if action in ("claim_accept", "claim_reject"):
        claim = tags.resolve_claim(con, int(f.get("id", 0)), action == "claim_accept", "admin")
        return {"accepted": "Claim confirmed: tags swapped.", "rejected": "Claim rejected.",
                "stale": "Tags changed since that claim, so it was closed without a swap."}[claim["status"]]
    if action == "drop_apply":
        tags.apply_drop(con, int(f.get("id", 0)))
        return "Drop applied."
    if action == "drop_dismiss":
        tags.dismiss_drop(con, int(f.get("id", 0)))
        return "Drop excused."
    if action == "settings":
        tags.set_setting(con, "miss_limit", f.get("miss_limit"))
        tags.set_setting(con, "drop_places", f.get("drop_places"))
        return "Settings saved."
    raise ValueError("Unknown action.")
