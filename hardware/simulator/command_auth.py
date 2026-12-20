"""Signed commands (issue #115): a room controller obeys only the server.

Every command carries the time it was sent and a signature made with the room's command key.
The signature is HMAC-SHA256 of: the time (seconds since 1970), a newline, and the body
exactly as sent. The same calculation is in backend/command_signature.py (the server) and
hardware/room-node/src/command_auth.cpp (the ESP32). Change one - change all three.
"""

import hashlib
import hmac
import time

TIME_HEADER = "X-Aklima-Time"
SIGNATURE_HEADER = "X-Aklima-Signature"
MAX_AGE_SEC = 60  # an older command may be a recording that somebody sends again


def command_key(room_id, secret):
    """The command key of a room, from the server's secret. Never sent over the network,
    unlike the key of the sensor readings (#114)."""
    return hmac.new(secret.encode("utf-8"), f"command:{room_id}".encode("utf-8"), hashlib.sha256).hexdigest()


def signature(key, stamp, body):
    return hmac.new(key.encode("utf-8"), stamp.encode("ascii") + b"\n" + body, hashlib.sha256).hexdigest()


def signed_headers(key, body, now=None):
    """The headers to add to a command. body: the bytes that are sent."""
    stamp = str(int(time.time() if now is None else now))
    return {TIME_HEADER: stamp, SIGNATURE_HEADER: signature(key, stamp, body)}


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
