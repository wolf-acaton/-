"""Signed commands (issue #115): a room controller obeys only the server.

Every command carries the time it was sent and a signature made with the room's command key.
The signature itself is calculated by the server's own file (backend/command_signature.py).
The ESP32 does the same check in hardware/room-node/src/command_auth.cpp.
"""

import hmac
import time

from rooms import load_backend_module

_server = load_backend_module("aklima_command_signature", "command_signature.py")
TIME_HEADER, SIGNATURE_HEADER = _server.TIME_HEADER, _server.SIGNATURE_HEADER
signature, signed_headers = _server.signature, _server.signed_headers

MAX_AGE_SEC = 60  # an older command may be a recording that somebody sends again


class RoomCommands:
    """The commands one room already obeyed, so that a recording of one is not obeyed again.

    The age check alone is not enough: a recording still works for a minute, and longer if somebody
    sets the clock of the controller back.
    """

    def __init__(self):
        self.newest = 0
        self.obeyed = {}  # signature -> when it was signed

    def error(self, key, headers, body, now=None):
        """Like command_error. A command that passes is remembered."""
        error = command_error(key, headers, body, now)
        if error:
            return error
        stamp, given = int(headers.get(TIME_HEADER)), headers.get(SIGNATURE_HEADER)
        if given in self.obeyed or stamp < self.newest - MAX_AGE_SEC:
            return "the command was already used"
        self.newest = max(self.newest, stamp)
        self.obeyed[given] = stamp
        self.obeyed = {s: t for s, t in self.obeyed.items() if t >= self.newest - MAX_AGE_SEC}
        return None


def command_error(key, headers, body, now=None):
    """Why the command must be refused, or None when it is really from the server.

    The real clock is used, not the simulated one: the server signs with its own clock.
    """
    if not key:
        return "this room has no key"
    stamp = headers.get(TIME_HEADER) or ""
    given = headers.get(SIGNATURE_HEADER) or ""
    if not given or not (stamp.isascii() and stamp.isdigit() and len(stamp) <= 10):
        return "the command is not signed"
    if not hmac.compare_digest(given.encode("utf-8"), signature(key, stamp, body).encode("ascii")):
        return "wrong signature"
    if abs((time.time() if now is None else now) - int(stamp)) > MAX_AGE_SEC:
        return "the command is too old (or the clocks do not match)"
    return None
