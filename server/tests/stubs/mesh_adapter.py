"""Test stand-in for the league app's `mesh_adapter` module (see accounts.py here)."""


def event_name(event):
    """Name of a meshcore event's type, e.g. 'MSG_SENT', or None."""
    return getattr(getattr(event, "type", None), "name", None)
