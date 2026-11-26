# League server modules

The Python side of the tag league, as it runs on the Visalia league Pi. These modules plug into the
league's Flask website and MeshCore listener; the rest of that app (accounts, sign-in, score intake,
site theme) is not part of this repository, so treat this folder as a reference implementation.

| File | What |
| --- | --- |
| `tags.py` | SQLite schema and rules: courses and layouts, tag order and swaps, challenges/claims, radio registration, link codes and onboarding, events and attendance, no-show drops, the `DG1` numbers line |
| `tag_radio.py` | Radio messaging: parses `DG` commands, outbox with ACK waits and retries, number pushes |
| `tags_web.py` | Organizer admin page, public `/tags` page, `/start` onboarding page |
| `tests/` | Tests using temporary databases and a fake radio |

`tag_radio.TagDesk` expects a [meshcore](https://pypi.org/project/meshcore/) `MeshCore` connection and
a radio wrapper that serializes sends; `tags.initialize()` expects the league's score and account
tables to exist already.
