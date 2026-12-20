"""Send one IR command to a room controller (issue #10) - or to the simulator.

The real controller and the simulator answer the same command in the same way,
so you can practise now with dummy data and later point it at the real board.

    python hardware/room-node/tools/send_command.py 101-A on
    python hardware/room-node/tools/send_command.py 101-A set --setpoint 23
    python hardware/room-node/tools/send_command.py 101-A off --to http://192.168.1.31:8100

--to   where the controller listens. Default: the simulator on this computer.
       For a real board use the IP it prints when it starts (or "command_url" in its messages).

Only the Python standard library is needed.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "simulator"))
from command_auth import signed_headers  # noqa: E402

SIMULATOR = "http://127.0.0.1:8100"


def build_command(ac_id, action, setpoint=None, mode=None):
    """The body of POST /command, as the server will send it (same as the simulator expects)."""
    if action not in ("on", "off", "set"):
        raise ValueError("action must be on, off or set")
    body = {"ac_id": ac_id, "action": action, "channel": "ir"}
    if setpoint is not None:
        body["setpoint"] = setpoint
    if mode is not None:
        body["mode"] = mode
    return body


def send_command(target, body, token=None, timeout=5, key=None):
    """POST the command. Returns (status code, answer as dict)."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Aklima-Token"] = token
    data = json.dumps(body).encode("utf-8")
    if key:
        headers.update(signed_headers(key, data))
    req = urllib.request.Request(target.rstrip("/") + "/command", data=data,
                                 method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8") or "{}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("ac_id", help='e.g. "101-A"')
    p.add_argument("action", choices=["on", "off", "set"])
    p.add_argument("--setpoint", type=float, help="temperature, e.g. 24")
    p.add_argument("--mode", choices=["cool", "heat"])
    p.add_argument("--to", default=SIMULATOR, help=f"controller address (default: simulator, {SIMULATOR})")
    p.add_argument("--token", help="X-Aklima-Token, if COMMAND_TOKEN is set in config.h")
    p.add_argument("--key", help="the key of the room: signs the command like the server does (#115)")
    args = p.parse_args(argv)

    body = build_command(args.ac_id, args.action, args.setpoint, args.mode)
    try:
        code, answer = send_command(args.to, body, args.token, key=args.key)
    except (urllib.error.URLError, OSError) as e:
        print(f"Cannot reach {args.to}: {e}")
        print("Is the simulator / the board running? For a board, is it on the same network?")
        return 1
    if code == 200 and answer.get("sent"):
        print(f"sent: {args.ac_id} {args.action}  ({json.dumps(answer, ensure_ascii=False)})")
        print("IR is one-way: check in a few minutes that the air next to the AC changed.")
        return 0
    print(f"refused ({code}): {answer.get('error', answer)}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
