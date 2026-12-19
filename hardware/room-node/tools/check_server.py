"""A tiny test server for the room controller (issue #5).

Use it before the real backend (issue #8) is ready, or to check one room on its own:
it listens where the controller sends, checks every message, and prints it in plain words.

    python hardware/room-node/tools/check_server.py            (port 8000)
    python hardware/room-node/tools/check_server.py --port 8001

Only the Python standard library is needed.
"""

import argparse
import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PATH = "/api/sensors/readings"

# A temperature next to the AC this many degrees below the room = cold air = the AC is cooling.
COOLING_GAP = 4.0


def validate(msg):
    """Return a list of problems in one message (empty list = valid).

    The format is the one the simulator sends (hardware/simulator/model.py, readings()).
    Missing sensors are allowed: a sensor that does not answer is left out on purpose.
    """
    problems = []
    if not isinstance(msg, dict):
        return ["the message is not a JSON object"]
    for key in ("controller_id", "room_id", "acs"):
        if key not in msg:
            problems.append(f"missing '{key}'")
    if "room_id" in msg and not isinstance(msg["room_id"], str):
        problems.append("'room_id' must be a string, e.g. \"101\"")
    if "timestamp" in msg:
        try:
            datetime.fromisoformat(msg["timestamp"])
        except (TypeError, ValueError):
            problems.append("'timestamp' is not ISO format (2026-12-17T09:30:00)")
    if "command_url" in msg and not str(msg["command_url"]).startswith("http://"):
        problems.append("'command_url' must look like http://<ip>:8100")
    if "presence" in msg and not isinstance(msg["presence"], bool):
        problems.append("'presence' must be true or false")
    if "room_temp" in msg and not isinstance(msg["room_temp"], (int, float)):
        problems.append("'room_temp' must be a number")
    acs = msg.get("acs", [])
    if not isinstance(acs, list):
        problems.append("'acs' must be a list")
        acs = []
    for ac in acs:
        if not isinstance(ac, dict) or "ac_id" not in ac:
            problems.append("every item in 'acs' needs an 'ac_id'")
            continue
        for key in ("temp_near_ac", "current_amps"):
            if key in ac and not isinstance(ac[key], (int, float)):
                problems.append(f"{ac['ac_id']}: '{key}' must be a number")
    return problems


def describe(msg):
    """One readable line for a valid message."""
    parts = [f"room {msg['room_id']}"]
    if "presence" in msg:
        parts.append("OCCUPIED" if msg["presence"] else "empty")
    else:
        parts.append("presence sensor MISSING")
    room_temp = msg.get("room_temp")
    parts.append(f"room {room_temp}C" if room_temp is not None else "room temp MISSING")
    for ac in msg["acs"]:
        t = ac.get("temp_near_ac")
        if t is None:
            parts.append(f"{ac['ac_id']}: sensor MISSING")
        elif room_temp is not None and t <= room_temp - COOLING_GAP:
            parts.append(f"{ac['ac_id']}: {t}C (cold air, cooling)")
        else:
            parts.append(f"{ac['ac_id']}: {t}C (off)")
    return " | ".join(parts)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != PATH:
            self._reply(404, {"error": f"use {PATH}"})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            msg = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            print(f"[{self._now()}] BAD: body is not JSON")
            self._reply(400, {"error": "body must be JSON"})
            return
        problems = validate(msg)
        if problems:
            print(f"[{self._now()}] BAD from {self.client_address[0]}: {'; '.join(problems)}")
            print(f"           {json.dumps(msg, ensure_ascii=False)}")
            self._reply(400, {"errors": problems})
            return
        print(f"[{self._now()}] {describe(msg)}")
        self._reply(200, {"status": "ok"})

    def _reply(self, code, body):
        data = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @staticmethod
    def _now():
        return datetime.now().strftime("%H:%M:%S")

    def log_message(self, *args):  # keep the output clean
        pass


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8000)
    args = p.parse_args()
    server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    print(f"Waiting for room controllers on port {args.port}, path {PATH}  (Ctrl+C to stop)")
    print("In config.h, SERVER_URL must use THIS computer's IP address, not localhost.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
