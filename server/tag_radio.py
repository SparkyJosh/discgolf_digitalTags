"""Tag radios over MeshCore direct messages.

Radio -> Pi (DM to the listener's companion), registered radios only:
  DG HELLO         new radio: reply with a one-time code for the website's Start here page
  DG RANK          check in: reply with current numbers (also sent at power-on)
  DG CLAIM 7       "I beat the holder of tag 7" -> asks that holder to confirm
  DG YES 7 / NO 7  holder of tag 7 accepts or rejects the claim on their tag
Pi -> radio:
  DG1;V=12;T=7;E=12-06 Tag night;R=Plaza L:3/11,Mooney:1/8   numbers + next event
  DG CONFIRM 7 Joe      Joe claims your tag 7: answer DG YES 7 or DG NO 7
  DG OK ... / DG ERR ...  short results

Delivery: every DM waits (20-60 s) for the radio's MeshCore ACK. A check-in reply or a
confirm request is retried up to 3 times. Pushes (numbers changed) are sent
to each registered radio whose numbers differ from the last ones it ACKed;
a failed push is retried after 30 minutes, at most 3 times in a row, and
after that the radio catches up at its next check-in. A repeat of the same
incoming command (lost ACK) is handled once, and a newer numbers message
replaces an older one still waiting to go out.

Identity: a radio speaks for a player only through its registered public key
(prefix match), never its display name. Nothing here touches scores or chat.
"""

import asyncio
import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import tags
from accounts import transaction, utc_now

LOG = logging.getLogger(__name__)
PACIFIC = ZoneInfo("America/Los_Angeles")
COMMAND = re.compile(r"\s*DG\s+(HELLO|RANK|CLAIM|YES|NO)(?:\s+#?(\d{1,4}))?\s*$", re.IGNORECASE)
REPLY_RETRIES = 3
PUSH_RETRY_SECS = 1800
PUSH_FAILS_MAX = 3
WARN_EVERY = 3600
TX_SEND_TIMEOUT = 35
ACK_WAIT_MIN, ACK_WAIT_MAX = 20, 60
DUPLICATE_SECS = 120
USAGE = "DG ERR use: DG RANK, DG CLAIM n, DG YES n, DG NO n"
LINK_URL = "visaliadiscgolf.com/start"


def parse(text):
    """('RANK'|'CLAIM'|'YES'|'NO', number or None), or None if not a DG command."""
    if not isinstance(text, str):
        return None
    text = text.strip("\0").strip()
    if text[:3].upper() != "DG ":
        return None
    m = COMMAND.fullmatch(text)
    if m is None:
        return ("BAD", None)
    return m.group(1).upper(), int(m.group(2)) if m.group(2) else None


def today():
    return datetime.now(PACIFIC).strftime("%Y-%m-%d")


def month():
    return datetime.now(PACIFIC).strftime("%Y-%m")


def radio_keys(con, player):
    return [r[0] for r in con.execute(
        "SELECT pubkey FROM tag_radios WHERE active=1 AND player_name=?", (player,))]


def numbers_line(con, player):
    return tags.rank_line(tags.rank_summary(con, player, month()), tags.next_event(con, today()))


def queue(con, pubkey, text, kind, version=0):
    """Add a DM to the outbox. A newer numbers message replaces any older one that
    has not gone out yet, and an identical reply already waiting is not doubled."""
    text = text[:150]
    if kind in ("rank", "push"):
        con.execute("DELETE FROM tag_outbox WHERE pubkey=? AND status='pending' AND kind IN ('rank', 'push')",
                    (pubkey,))
    elif con.execute("SELECT 1 FROM tag_outbox WHERE pubkey=? AND status='pending' AND kind=? AND text=?",
                     (pubkey, kind, text)).fetchone():
        return
    con.execute("INSERT INTO tag_outbox(created_at, pubkey, text, kind, version) VALUES (?, ?, ?, ?, ?)",
                (utc_now(), pubkey, text, kind, version))


def strip_version(line):
    return re.sub(r";V=\d+", "", line or "")


def handle(con, sender, text, now):
    """Process one DG direct message. Returns a short description for the log, or None."""
    command = parse(text)
    if command is None:
        return None
    player = tags.radio_player(con, sender)
    if player is None:
        if command[0] == "HELLO" and tags.HEX.fullmatch(sender):
            code = tags.link_code(con, sender)
            queue(con, sender, f"DG CODE {code} enter it with your name at {LINK_URL} (1 hour)", "reply")
            return "link code sent"
        return "unregistered"
    key = con.execute("SELECT pubkey FROM tag_radios WHERE active=1 AND (substr(pubkey, 1, length(?))=? "
                      "OR substr(?, 1, length(pubkey))=pubkey)", (sender, sender, sender)).fetchone()[0]
    con.execute("UPDATE tag_radios SET last_seen=? WHERE pubkey=?", (utc_now(), key))
    verb, number = command
    version = tags.setting(con, "rank_version")
    try:
        if verb in ("RANK", "HELLO"):
            queue(con, key, numbers_line(con, player), "rank", version)
            return f"check-in from {player}"
        if verb == "BAD" or number is None:
            queue(con, key, USAGE, "reply")
            return "bad command"
        if verb == "CLAIM":
            claim_id, loser = tags.create_claim(con, player, number)
            targets = radio_keys(con, loser)
            for target in targets:
                queue(con, target, f"DG CONFIRM {number} {player}"[:60], "confirm")
            queue(con, key, f"DG OK #{number} claim sent to {loser}" if targets else
                  f"DG OK #{number} claim waiting: {loser} has no tag radio; organizer confirms", "reply")
            return f"claim {claim_id} on #{number}"
        claim = con.execute("SELECT id, winner_name FROM tag_claims WHERE status='pending' AND loser_name=? "
                            "AND loser_tag=? ORDER BY id DESC LIMIT 1", (player, number)).fetchone()
        tags.expire_claims(con)
        if claim is None:
            raise ValueError(f"No pending claim on #{number}.")
        result = tags.resolve_claim(con, claim["id"], verb == "YES", f"radio:{player}")
        winner_keys = radio_keys(con, result["winner_name"])
        if result["status"] == "accepted":
            queue(con, key, f"DG OK #{number} to {result['winner_name']}, you now #{result['winner_tag']}", "reply")
        elif result["status"] == "rejected":
            queue(con, key, f"DG OK rejected claim on #{number}", "reply")
            for target in winner_keys:
                queue(con, target, f"DG NO #{number} {player} rejected your claim", "reply")
        else:
            queue(con, key, f"DG ERR #{number} tags changed since the claim; claim again", "reply")
        return f"claim {claim['id']} {result['status']}"
    except ValueError as exc:
        queue(con, key, f"DG ERR {exc}"[:120], "reply")
        return f"refused: {exc}"


def plan_pushes(con, now):
    """Queue a numbers push for each registered radio whose numbers changed since
    the last ones it acknowledged. Returns how many were queued."""
    queued = 0
    version = tags.setting(con, "rank_version")
    for radio in con.execute("SELECT pubkey, player_name FROM tag_radios WHERE active=1").fetchall():
        key = radio["pubkey"]
        busy = con.execute("SELECT 1 FROM tag_outbox WHERE pubkey=? AND status IN ('pending', 'sent') "
                           "AND kind IN ('push', 'rank')", (key,)).fetchone()
        if busy:
            continue
        line = numbers_line(con, radio["player_name"])
        acked = con.execute("SELECT text FROM tag_outbox WHERE pubkey=? AND status='acked' "
                            "AND kind IN ('push', 'rank') ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        if acked and strip_version(acked[0]) == strip_version(line):
            continue
        recent = con.execute("SELECT status, next_at FROM tag_outbox WHERE pubkey=? AND kind IN ('push', 'rank') "
                             "ORDER BY id DESC LIMIT ?", (key, PUSH_FAILS_MAX)).fetchall()
        if recent and recent[0]["status"] == "failed":
            if len(recent) == PUSH_FAILS_MAX and all(r["status"] == "failed" for r in recent):
                continue                    # out of reach: wait for its check-in
            if now < recent[0]["next_at"]:
                continue
        queue(con, key, line, "push", version)
        queued += 1
    return queued


def claim_next(con, now):
    row = con.execute("SELECT * FROM tag_outbox WHERE status='pending' AND next_at <= ? ORDER BY "
                      "CASE kind WHEN 'rank' THEN 0 WHEN 'reply' THEN 1 WHEN 'confirm' THEN 2 ELSE 3 END, id "
                      "LIMIT 1", (now,)).fetchone()
    if row is None:
        return None
    con.execute("UPDATE tag_outbox SET status='sent', attempts=attempts+1 WHERE id=?", (row["id"],))
    return dict(row)


def finish(con, row, acked, now):
    if acked:
        con.execute("UPDATE tag_outbox SET status='acked', done_at=? WHERE id=?", (utc_now(), row["id"]))
        if row["kind"] in ("push", "rank"):
            con.execute("UPDATE tag_radios SET sent_version=MAX(sent_version, ?) WHERE pubkey=?",
                        (row["version"], row["pubkey"]))
        return
    attempts = row["attempts"] + 1
    if row["kind"] != "push" and attempts < REPLY_RETRIES:
        con.execute("UPDATE tag_outbox SET status='pending', next_at=? WHERE id=?", (now + 20 * attempts, row["id"]))
    else:
        con.execute("UPDATE tag_outbox SET status='failed', done_at=?, next_at=? WHERE id=?",
                    (utc_now(), now + PUSH_RETRY_SECS, row["id"]))


def registered_prefixes(database):
    """Keys the contact pruner must keep (a pruned contact cannot get DMs)."""
    from accounts import connect
    con = connect(database)
    try:
        return [r[0] for r in con.execute("SELECT pubkey FROM tag_radios WHERE active=1")]
    except Exception:  # noqa: BLE001 - tables not created yet
        return []
    finally:
        con.close()


class TagDesk:
    def __init__(self, database, clock=time.time, gap=4, idle=5, plan_every=60, first_delay=20,
                 ack_min=ACK_WAIT_MIN):
        self.database = database
        self.clock = clock
        self.gap, self.idle, self.plan_every, self.first_delay = gap, idle, plan_every, first_delay
        self.ack_min = ack_min
        self.warned = {}
        self.seen = {}
        self.next_plan = 0
        self.ready = False

    def _ensure(self):
        if not self.ready:
            tags.initialize(self.database)
            with transaction(self.database) as con:
                # A restart mid-send: an unconfirmed DM goes back in the queue.
                con.execute("UPDATE tag_outbox SET status='pending' WHERE status='sent'")
            self.ready = True

    def ingest(self, payload):
        """One CONTACT_MSG_RECV payload. Returns True if it was a DG command."""
        if not isinstance(payload, dict) or payload.get("txt_type", 0) != 0:
            return False
        text = payload.get("text")
        if parse(text) is None:
            return False
        sender = str(payload.get("pubkey_prefix") or "").lower()
        now = self.clock()
        if self._duplicate(sender, payload, text, now):
            LOG.info("Tag command repeat from %s ignored", sender[:6])
            return True
        self._ensure()
        with transaction(self.database) as con:
            result = handle(con, sender, text, now)
            if result == "unregistered":
                if now - self.warned.get(sender, -1e9) >= WARN_EVERY and tags.HEX.fullmatch(sender):
                    self.warned[sender] = now
                    queue(con, sender, f"DG ERR radio not linked: send DG HELLO for a code ({LINK_URL})", "reply")
                LOG.info("Tag command from unregistered radio %s", sender[:6])
            else:
                LOG.info("Tag radio: %s", result)
        return True

    def _duplicate(self, sender, payload, text, now):
        """A radio that missed our ACK sends the same DM again: handle it once.
        Same sender timestamp + text = same message; without a timestamp, the
        same text within DUPLICATE_SECS counts as a repeat."""
        self.seen = {k: t for k, t in self.seen.items() if now - t < DUPLICATE_SECS}
        stamp = payload.get("sender_timestamp")
        key = (sender, stamp if stamp else None, text.strip("\0").strip().upper())
        if key in self.seen:
            return True
        self.seen[key] = now
        return False

    def _claim(self):
        self._ensure()
        now = self.clock()
        with transaction(self.database) as con:
            if now >= self.next_plan:
                self.next_plan = now + self.plan_every
                tags.expire_claims(con)
                queued = plan_pushes(con, now)
                if queued:
                    LOG.info("Tag radios: %s number update(s) queued", queued)
            return claim_next(con, now)

    def _finish(self, row, acked):
        with transaction(self.database) as con:
            finish(con, row, acked, self.clock())

    async def send_dm(self, mc, radio, key, text):
        """Send one DM and wait for its ACK. True = delivered, False = not confirmed.
        Raises ConnectionError when the send itself had no clear result."""
        from meshcore import EventType

        from mesh_adapter import event_name

        acks, arrived = set(), asyncio.Event()

        def on_ack(event):
            payload = getattr(event, "payload", None)
            if isinstance(payload, dict) and payload.get("code") is not None:
                code = payload["code"]
                acks.add(code.hex() if isinstance(code, (bytes, bytearray)) else str(code).lower())
                arrived.set()

        subscription = mc.subscribe(EventType.ACK, on_ack)   # before sending: fast ACKs count
        try:
            async with radio._lock:
                radio.require_connection()
                try:
                    sent = await asyncio.wait_for(mc.commands.send_msg(key, text), timeout=TX_SEND_TIMEOUT)
                except BaseException:
                    radio.usable = False
                    raise
                name = event_name(sent)
                payload = getattr(sent, "payload", {}) or {}
                if name != "MSG_SENT":
                    if name == "ERROR" and isinstance(payload, dict) and "code" in payload:
                        return False                 # definite refusal (e.g. contact not known)
                    radio.usable = False
                    raise ConnectionError("Tag DM send had no clear result.")
            expected = payload.get("expected_ack")
            expected = expected.hex() if isinstance(expected, (bytes, bytearray)) else str(expected).lower()
            suggested = payload.get("suggested_timeout")
            wait = suggested / 1000 * 1.5 if isinstance(suggested, (int, float)) and suggested > 0 else 20
            deadline = self.clock() + min(ACK_WAIT_MAX, max(self.ack_min, wait))
            while expected not in acks:
                remaining = deadline - self.clock()
                if remaining <= 0:
                    return False
                arrived.clear()
                try:
                    await asyncio.wait_for(arrived.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    return False
            return True
        finally:
            subscription.unsubscribe()

    async def send_once(self, mc, radio):
        row = await asyncio.to_thread(self._claim)
        if row is None:
            return False
        acked = False
        try:
            acked = await self.send_dm(mc, radio, row["pubkey"], row["text"])
        finally:
            await asyncio.to_thread(self._finish, row, acked)
        LOG.info("Tag DM %s to %s: %s", row["kind"], row["pubkey"][:6], "acked" if acked else "no ack")
        return True

    async def run(self, mc, radio):
        await asyncio.sleep(self.first_delay)
        while True:
            try:
                worked = await self.send_once(mc, radio)
            except (ConnectionError, asyncio.CancelledError):
                raise
            except Exception as exc:  # noqa: BLE001 - never stop score intake over a tag DM
                LOG.warning("Tag radio error: %s", type(exc).__name__)
                worked = False
            await asyncio.sleep(self.gap if worked else self.idle)
