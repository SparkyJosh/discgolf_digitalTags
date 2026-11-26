"""Tag league admin page: temporary database, no radio, no network."""

import re
import secrets
import tempfile
from pathlib import Path

PASSWORD = "Temporary-tags-test-password"
HTTPS = "https://visaliadiscgolf.com"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    from accounts import bootstrap_admin
    from accounts import initialize as initialize_accounts
    from mesh_store import initialize as initialize_mesh
    from migrate import make_fixture, migrate
    from production_common import initialize_web_schema

    with tempfile.TemporaryDirectory(prefix="discgolf-tags-web-test-") as directory:
        database = Path(directory) / "web.db"
        make_fixture(database, [])
        migrate(database)
        initialize_accounts(database)
        initialize_mesh(database)
        initialize_web_schema(database)
        bootstrap_admin(database, "test-admin", PASSWORD)

        from production_web import build_app
        client = build_app(database, secrets.token_bytes(32)).test_client()

        check(client.get("/admin/tags", base_url=HTTPS).status_code == 403, "Public saw tag admin")
        check(client.post("/admin/tags/assign", base_url=HTTPS,
                          data={"player": "X", "tag": "1"}).status_code in (400, 403), "Unauthenticated post")
        home = client.get("/", base_url=HTTPS).get_data(as_text=True)
        check("New here? Start here" in home and "/assets/listener-qr.svg" in home, "Home page Start here panel")
        qr = client.get("/assets/listener-qr.svg", base_url=HTTPS)
        check(qr.status_code == 200 and qr.mimetype == "image/svg+xml", "QR asset")
        check(client.get("/tags/link", base_url=HTTPS).status_code == 301, "Old link page not redirected")
        start = client.get("/start", base_url=HTTPS).get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', start).group(1)
        bad = client.post("/start", base_url=HTTPS, data={"csrf_token": token, "code": "123456", "name": "Zed"})
        check(bad.status_code == 400 and "wrong or has expired" in bad.get_data(as_text=True), "Bad code accepted")
        import accounts
        import tags
        with accounts.transaction(database) as con:
            code = tags.link_code(con, "abcdef123456")
        ok = client.post("/start", base_url=HTTPS, data={"csrf_token": token, "code": code, "name": "Zed"})
        check(ok.status_code == 200 and "waiting for an organizer" in ok.get_data(as_text=True), "Start failed")
        print("PASS: Admin-only; home Start here panel + QR; /start turns a code + name into a pending request")

        login = client.get("/login", base_url=HTTPS)
        token = re.search(r'name="csrf_token" value="([^"]+)"', login.get_data(as_text=True)).group(1)
        client.post("/login", base_url=HTTPS,
                    data={"username": "test-admin", "password": PASSWORD, "csrf_token": token})
        html = client.get("/admin/tags", base_url=HTTPS).get_data(as_text=True)
        check("Tag order" in html and "Tag radios" in html, "Admin page missing sections")
        token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)

        def post(action, **data):
            return client.post(f"/admin/tags/{action}", base_url=HTTPS, data={"csrf_token": token, **data})

        check(post("assign", player="Ann", tag="1").status_code == 303, "Assign failed")
        check(post("assign", player="Bob", tag="2").status_code == 303, "Assign 2 failed")
        bad = post("assign", player="Cat", tag="1")
        check(bad.status_code == 400 and "held by Ann" in bad.get_data(as_text=True), "Occupied tag not refused")
        check(post("challenge", winner="Bob", loser="Ann").status_code == 303, "Challenge failed")
        html = client.get("/admin/tags", base_url=HTTPS).get_data(as_text=True)
        check(re.search(r"#1</td><td>Bob", html), "Swap not shown")
        check(post("radio", pubkey="A1B2C3D4E5F6", player="Bob", label="Heltec").status_code == 303, "Radio")
        check(post("radio", pubkey="zz", player="Bob").status_code == 400, "Bad key accepted")
        check(post("course", name="Plaza Park").status_code == 303, "Course")
        check(post("layout", course_id="1", name="Long", short="L", holes="18", par="60").status_code == 303,
              "Layout")
        check(post("event", day="2099-01-01", name="Tag night").status_code == 303, "Event")
        check(post("attendance", id="1", present=["Ann", "Bob"]).status_code == 303, "Attendance")
        check(post("settings", miss_limit="2", drop_places="1").status_code == 303, "Settings")
        check(post("settings", miss_limit="0", drop_places="1").status_code == 400, "Bad setting accepted")
        check(post("nonsense").status_code == 404, "Unknown action accepted")
        html = client.get("/admin/tags", base_url=HTTPS).get_data(as_text=True)
        check("a1b2c3d4e5f6" in html and "Plaza Park" in html and "Long (L, 18 holes, par 60)" in html,
              "Radio/course not listed")
        check("Zed" in html and "abcdef123456" in html, "Waiting radio not on admin page")
        rid = re.search(r'action="/admin/tags/onboard_approve">\s*<input[^>]+>\s*<input type="hidden" name="id" value="(\d+)"',
                        html).group(1)
        check(post("onboard_approve", id=rid, player="Zed Smith").status_code == 303, "Approve failed")
        with accounts.transaction(database) as con:
            check(tags.radio_player(con, "abcdef123456") == "Zed Smith", "Approved radio not registered")
        check(post("radio_retire", pubkey="a1b2c3d4e5f6").status_code == 303, "Retire failed")
        with accounts.transaction(database) as con:
            off = con.execute("SELECT text FROM tag_outbox WHERE pubkey='a1b2c3d4e5f6' ORDER BY id DESC").fetchone()
            check(off and off[0].startswith("DG OFF"), "Retired radio not told to clear its tag")
            check(tags.radio_player(con, "a1b2c3d4e5f6") is None, "Retired radio still linked")
        print("PASS: Assign, refuse occupied tag, challenge swap, radio, course/layout, event, settings, retire")

        with accounts.transaction(database) as con:
            tags.assign_tag(con, "<b>Evil</b>", 7)
        public = client.__class__(client.application)          # signed-out visitor
        page = public.get("/tags", base_url=HTTPS)
        html = page.get_data(as_text=True)
        check(page.status_code == 200 and 'data-discgolf-theme="1"' in html, "Public tags page not themed")
        check(re.search(r"#1</td><td>Bob", html) and re.search(r"#2</td><td>Ann", html), "Public tag order")
        check("Bob took #1 from Ann (now #2)" in html, "Recent tag change missing")
        check("2099-01-01" in html and "Tag night" in html, "Upcoming event missing")
        check("<b>Evil</b>" not in html and "&lt;b&gt;Evil" in html, "Name not escaped on public page")
        check("a1b2c3d4e5f6" not in html and "abcdef123456" not in html and "Zed" not in html,
              "Public page leaked radio keys or pending requests")
        check('href="/tags"' in html, "Tags link missing from header")
        check(public.get("/tags?month=2026-13", base_url=HTTPS).status_code == 404, "Bad month accepted")
        check(public.get("/tags?month=2026-11", base_url=HTTPS).status_code == 200, "Month view failed")
        print("PASS: Public /tags page: tag order, events, boards, recent changes; escaped; no keys")
        print()
        print("ALL TAG ADMIN CHECKS PASSED - temporary files only.")


if __name__ == "__main__":
    main()
