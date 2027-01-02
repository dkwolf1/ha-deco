"""Block or unblock one client over TMP, the way the Deco app does."""

from .exceptions import UnexpectedApiException

# Not in the library's write table, so these are sent with client.raw().
BLOCK_CLIENT_OPCODE = 0x4017
UNBLOCK_CLIENT_OPCODE = 0x4019


def _mac_key(mac) -> str | None:
    if not isinstance(mac, str):
        return None
    key = mac.replace("-", "").replace(":", "").upper()
    return key if len(key) == 12 else None


def _matching(client, name, key) -> list[dict]:
    """Return the rows for one client, or fail on an unknown list shape."""
    reply = client.get(name)
    rows = reply.get("client_list") if isinstance(reply, dict) else None
    if rows == {}:
        return []  # Some firmware returns an empty object instead of a list.
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise UnexpectedApiException(f"Deco returned an invalid {name}")
    matches = [row for row in rows if _mac_key(row.get("mac")) == key]
    if len(matches) > 1:
        raise UnexpectedApiException(f"Deco listed this client twice in {name}")
    return matches


def write_client_blocked(client, mac: str, blocked: bool) -> bool:
    """Write one block list change once and verify it; return whether it changed.

    Some firmware (seen on BE63 and BE65) stores an entry from the web API without
    applying it. This command also makes the router apply its block list.
    """
    key = _mac_key(mac)
    if key is None:
        raise UnexpectedApiException("A client MAC address is required")
    before = _matching(client, "blocked_list", key)
    if bool(before) == blocked:
        return False

    if blocked:
        row = next(iter(_matching(client, "client_list", key)), {})
        # Like the app, send back exactly what the router reports for this client.
        entry = {name: row.get(name) for name in ("mac", "name", "client_type")}
        if not all(isinstance(value, str) and value for value in entry.values()):
            raise UnexpectedApiException("Deco did not report this client completely")
        client.raw(BLOCK_CLIENT_OPCODE, {"client_list": [entry]})
    else:
        client.raw(UNBLOCK_CLIENT_OPCODE, {"client_list": [before[0]["mac"]]})

    if bool(_matching(client, "blocked_list", key)) != blocked:
        raise UnexpectedApiException("Deco did not confirm the block list change")
    return True
