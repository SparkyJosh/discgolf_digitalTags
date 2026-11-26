"""Tag radio DMs: temporary database, fake companion, no real radio."""

import asyncio
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace

import accounts
import tag_radio
import tags

ANN, BOB, CAT = "aaaa11112222", "bbbb11112222", "cccc11112222"
STRANGER = "dddd11112222"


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
    return path


def outbox(db, status="pending"):
    con = accounts.connect(db)
    try:
        return [dict(r) for r in con.execute("SELECT * FROM tag_outbox WHERE status=? ORDER BY id", (status,))]
    finally:
        con.close()


def dm(desk, sender, text):
    return desk.ingest({"pubkey_prefix": sender, "text": text, "txt_type": 0})


class FakeRadio:
    def __init__(self):
        self._lock = asyncio.Lock()
        self.usable = True

    def require_connection(self):
        if not self.usable:
            raise ConnectionError("unusable")


class FakeMC:
    """send_msg returns MSG_SENT; an ACK follows unless the key is in `silent`."""

    def __init__(self, silent=()):
        from meshcore import EventType
        self.EventType = EventType
        self.handlers, self.sent, self.silent, self.n = [], [], set(silent), 0
        self.commands = SimpleNamespace(send_msg=self.send_msg)

    def subscribe(self, kind, handler):
        entry = (kind, handler)
        self.handlers.append(entry)
        return SimpleNamespace(unsubscribe=lambda: self.handlers.remove(entry))

    async def send_msg(self, key, text):
        self.n += 1
        code = self.n.to_bytes(4, "little")
        self.sent.append((key, text))
        if key not in self.silent:
            asyncio.get_running_loop().call_later(0.01, self.ack, code)
        return SimpleNamespace(type=self.EventType.MSG_SENT,
                               payload={"expected_ack": code, "suggested_timeout": 100})

    def ack(self, code):
        for kind, handler in list(self.handlers):
            if kind == self.EventType.ACK:
                handler(SimpleNamespace(payload={"code": code.hex()}))


async def drain(desk, mc, radio, limit=30):
    for _ in range(limit):
        if not await desk.send_once(mc, radio):
            return


def main():
    db = fresh_db()
    with accounts.transaction(db) as con:
        for name, tag, key in (("Ann", 1, ANN), ("Bob", 2, BOB), ("Cat", 3, CAT)):
            tags.assign_tag(con, name, tag)
            tags.register_radio(con, key + "00" * 26, name, "test")
        tags.add_event(con, "2099-12-06", "Tag night")

    clock = [1000.0]
    desk = tag_radio.TagDesk(db, clock=lambda: clock[0], ack_min=0.3)
    mc, radio = FakeMC(silent={CAT + "00" * 26}), FakeRadio()

    check(tag_radio.parse("DG rank") == ("RANK", None) and tag_radio.parse("dg claim #7") == ("CLAIM", 7),
          "Parser")
    check(tag_radio.parse("hello there") is None and tag_radio.parse("DG nonsense") == ("BAD", None),
          "Parser rejects")
    check(not desk.ingest({"pubkey_prefix": ANN, "text": "/score x", "txt_type": 0}), "Non-DG ignored")
    print("PASS: Parser")

    # Check-in: reply carries tag and next event, within 140 bytes.
    check(dm(desk, ANN, "DG RANK"), "Check-in not handled")
    asyncio.run(drain(desk, mc, radio))
    ann = [t for k, t in mc.sent if k.startswith(ANN)]
    check(len(ann) == 1, f"Ann should get exactly one numbers message, got {ann}")
    text = ann[0]
    check(text.startswith("DG1;V=") and ";T=1;" in text and "E=12-06 Tag night" in text,
          f"Check-in reply {text}")
    check(len(text.encode()) <= 140, "Reply too long")
    print("PASS: Check-in reply with tag + next event")

    # Unregistered radio: one hint per hour; DG HELLO gets a link code.
    dm(desk, STRANGER, "DG RANK")
    dm(desk, STRANGER, "DG RANK")
    hints = [t for k, t in [(r["pubkey"], r["text"]) for r in outbox(db)] if "not linked" in t]
    check(len(hints) == 1, f"Unregistered hint count {hints}")
    dm(desk, STRANGER, "DG HELLO")
    codes = [r["text"] for r in outbox(db) if r["text"].startswith("DG CODE ")]
    check(len(codes) == 1, "No link code")
    code = codes[0].split()[2]
    with accounts.transaction(db) as con:
        try:
            tags.start_onboarding(con, "000000" if code != "000000" else "111111", "Dan")
            check(False, "Wrong code accepted")
        except ValueError:
            pass
        key = tags.start_onboarding(con, code, "Dan")
        check(tags.radio_player(con, STRANGER) is None, "Radio linked before organizer approval")
        try:
            tags.start_onboarding(con, code, "Eve")
            check(False, "Code reused")
        except ValueError:
            pass
        request = tags.pending_onboarding(con)[0]
        check(request["player_name"] == "Dan" and key.startswith(STRANGER), "Pending request")
        tags.resolve_onboarding(con, request["id"], True, "Dan")
        check(tags.radio_player(con, STRANGER) == "Dan", "Approval did not register the radio")
    asyncio.run(drain(desk, mc, radio))
    print("PASS: Unregistered hint rate-limited; DG HELLO code -> pending request -> organizer approves")

    # Claim: Bob (#2) beat Ann (#1). Ann's radio gets a confirm; Ann says YES; tags swap.
    sent_before = len(mc.sent)
    dm(desk, BOB, "DG CLAIM 1")
    asyncio.run(drain(desk, mc, radio))
    new = mc.sent[sent_before:]
    check(any(k.startswith(ANN) and t == "DG CONFIRM 1 Bob" for k, t in new), f"No confirm to Ann {new}")
    check(any(k.startswith(BOB) and t.startswith("DG OK #1 claim sent to Ann") for k, t in new), "No OK to Bob")
    dm(desk, CAT, "DG CLAIM 3")                         # own tag
    dm(desk, CAT, "DG CLAIM 9")                         # nobody holds it
    errs = [r["text"] for r in outbox(db) if r["text"].startswith("DG ERR")]
    check(any("own tag" in e for e in errs) and any("Nobody holds #9" in e for e in errs), f"Claim errors {errs}")
    dm(desk, ANN, "DG YES 1")
    with accounts.transaction(db) as con:
        check(tags.tag_of(con, "Bob") == 1 and tags.tag_of(con, "Ann") == 2, "Claim did not swap tags")
    print("PASS: Claim -> confirm request -> YES swaps tags; bad claims refused")

    # Pushes: Bob and Ann's numbers changed -> pushed; ACKed pushes are not repeated.
    clock[0] += 120
    asyncio.run(drain(desk, mc, radio))
    pushed = [k[:12] for k, t in mc.sent if t.startswith("DG1;")]
    check(ANN in pushed[-4:] and BOB in pushed[-4:], f"Changed radios not pushed {pushed}")
    count = len(mc.sent)
    clock[0] += 120
    asyncio.run(drain(desk, mc, radio))
    check(not any(t.startswith("DG1;") for _, t in mc.sent[count:]), "Unchanged numbers pushed again")
    print("PASS: Pushes go only to radios whose numbers changed, once ACKed")

    # Cat never ACKs: retried after 30 min, at most 3 times in a row, then waits for check-in.
    with accounts.transaction(db) as con:
        tags.add_event(con, "2099-12-01", "Earlier night")     # changes everyone's E=
    for _ in range(6):
        clock[0] += tag_radio.PUSH_RETRY_SECS + 61
        asyncio.run(drain(desk, mc, radio))
    cat_pushes = [t for k, t in mc.sent if k.startswith(CAT) and t.startswith("DG1;")]
    check(len(cat_pushes) == tag_radio.PUSH_FAILS_MAX, f"Cat push attempts {len(cat_pushes)}")
    dm(desk, CAT, "DG RANK")
    asyncio.run(drain(desk, mc, radio))
    check(mc.sent[-1][0].startswith(CAT) and "E=12-01 Earlier night" in mc.sent[-1][1], "Check-in did not catch up")
    print("PASS: Unreachable radio: 3 push tries, then catches up at check-in")

    # NO: Ann (#2 now) claims #1 back, Bob rejects.
    dm(desk, ANN, "DG CLAIM 1")
    dm(desk, BOB, "DG NO 1")
    asyncio.run(drain(desk, mc, radio))
    check(any(k.startswith(ANN) and "rejected your claim" in t for k, t in mc.sent), "Winner not told of NO")
    with accounts.transaction(db) as con:
        check(tags.tag_of(con, "Bob") == 1, "Rejected claim moved tags")
    print("PASS: NO rejects and tells the claimer")

    # Lost ACK: the radio resends the same DM (same sender timestamp) -> handled once.
    check(tag_radio.ACK_WAIT_MIN >= 20, "ACK wait should be at least 20 s on the real mesh")
    clock[0] += 1
    before = len(outbox(db))
    for _ in range(3):
        desk.ingest({"pubkey_prefix": ANN, "text": "DG RANK", "txt_type": 0, "sender_timestamp": 1764190000})
    check(len(outbox(db)) == before + 1, f"Repeat DM queued more than one reply: {outbox(db)[before:]}")
    clock[0] += tag_radio.DUPLICATE_SECS + 1
    desk.ingest({"pubkey_prefix": ANN, "text": "DG RANK", "txt_type": 0, "sender_timestamp": 1764190500})
    ranks = [r for r in outbox(db) if r["pubkey"].startswith(ANN) and r["kind"] in ("rank", "push")]
    check(len(ranks) == 1, f"Newer numbers should replace the waiting one, got {len(ranks)}")
    with accounts.transaction(db) as con:
        tag_radio.queue(con, ANN + "00" * 26, "DG OK same", "reply")
        tag_radio.queue(con, ANN + "00" * 26, "DG OK same", "reply")
    check(sum(r["text"] == "DG OK same" for r in outbox(db)) == 1, "Identical waiting reply doubled")
    asyncio.run(drain(desk, mc, radio))
    print("PASS: Repeats handled once; newer numbers replace waiting ones; replies not doubled")
    print()
    print("ALL TAG RADIO CHECKS PASSED - fake radio and temporary files only.")


if __name__ == "__main__":
    main()
