# Tag radio protocol (v1)

Plain-text MeshCore direct messages between a tag radio and the league listener. Every message is
ASCII, at most 140 bytes, and starts with `DG`.

## Radio to listener

| Message | Meaning |
| --- | --- |
| `DG HELLO` | New radio: please send a link code |
| `DG RANK` | Check in: send my current numbers |
| `DG CLAIM 7` | I beat the holder of tag 7 |
| `DG YES 7` / `DG NO 7` | As holder of tag 7, I accept / reject the claim |

The listener can only read a DM from a radio it has heard, so requests go out as **advert, pause,
DM**:

- At boot: flood advert at about 15 s, then `DG HELLO` 30 s later. `DG HELLO` works for every radio:
  a linked radio gets its numbers back, a new one gets a link code.
- Every 6 hours: `DG RANK`.
- Holding the button on the tag page: `DG HELLO` (no numbers yet) or `DG RANK`, with an advert and
  30 s pause first if the last advert is more than 10 minutes old.
- Answering a `DG CONFIRM` prompt on the tag page: hold = `DG YES 7`, double-click = `DG NO 7`, sent
  straight away. The prompt stays up until the listener answers (`DG OK ...` / `DG ERR ...`).
- No answer within 2 minutes: advert, pause and ask once more; after that the screen says
  "No reply: hold to retry" (or "No reply: try again" with the claim prompt still showing).

## Listener to radio

| Message | Meaning |
| --- | --- |
| `DG1;V=12;T=7;E=12-06 Tag night;R=Plaza L:3/11,Mooney:1/8` | Numbers: rank version, tag, next event, placements (rank/players) per layout |
| `DG CODE 123456 ...` | One-time link code (valid 1 hour) |
| `DG CONFIRM 7 Joe` | Joe claims your tag 7; answer `DG YES 7` or `DG NO 7` |
| `DG OK ...` | Result; `DG OK welcome ...` means the radio was approved |
| `DG ERR ...` | Refused; `DG ERR radio not linked ...` means send `DG HELLO` |
| `DG OFF ...` | Radio removed from the league; clear the tag |

In `DG1` lines, fields are `;`-separated `key=value`; `T=-` means no tag. Placements are dropped from
the end to fit 140 bytes; tag and event never are.

## Delivery

- Every DM waits 20-60 s for the radio's MeshCore ACK.
- Replies and confirm requests are retried up to 3 times.
- Number updates are pushed only when they differ from the last ones the radio acknowledged. A
  failed push is retried after 30 minutes, at most 3 times in a row; after that the radio catches up
  at its next check-in.
- A repeated incoming command (same sender timestamp) is handled once.
