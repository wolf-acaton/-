"""Aklima room simulator (issue #3).

Pretends to be the hardware in all 38 rooms: sends presence, room temperature,
temperature next to each AC and current, every 5 simulated minutes, to the server.
Accepts on/off commands from the server, simulates the remote in the classroom,
and lets you turn on faults with a command.

Run (from the repo root):
    python hardware/simulator/simulator.py
See hardware/simulator/README.md for all the options.
"""

import argparse
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from command_auth import RoomCommands
from model import READING_EVERY_MIN, SimError, Simulation, make_start
from rooms import hhmm_to_min, load_backend_module, load_schedule_file

HELP = """Commands:
  status                     summary of the whole building
  status <room>              one room, e.g.  status 101
  faults                     list active faults
  fault cooling <AC>         AC runs but does not cool      e.g. fault cooling 101-A
  fault noresponse <AC>      AC ignores commands and remote  e.g. fault noresponse 203-B
  fault sensor <room> [s]    a sensor stops sending. s = all (default), presence,
                             room_temp, temp:<AC>, current:<AC>   e.g. fault sensor 305 presence
  clear <AC|room|all>        remove faults
  remote <AC> on|off|<temp>  someone in the class uses the remote   e.g. remote 101-A 22
  cmd <AC> on|off|<temp>     send a command as if from the server (IR)
  cmd <AC> on|off relay      open/close the contactor (only ACs with a relay)
  leave <room>               everybody leaves the room, even in a lesson   e.g. leave 102
  back <room>                the girls come back to the room               e.g. back 102
  backup <room>              what the room controller does without a server   e.g. backup 101
  speed <n>                  simulated minutes per real second (0 = as fast as possible)
  pause / resume
  quit"""


def run_command(sim, line, control):
    """Run one console command. Returns the text to print."""
    parts = line.strip().split()
    if not parts:
        return ""
    cmd, args = parts[0].lower(), parts[1:]
    try:
        if cmd in ("help", "?"):
            return HELP
        if cmd == "status":
            return sim.room_status(args[0]) if args else sim.summary_line()
        if cmd == "faults":
            faults = sim.active_faults()
            if not faults:
                return "no active faults"
            return "\n".join(
                f"  {f['type']}: {f['target']}" + (f" ({f['sensor']})" if "sensor" in f else "")
                for f in faults
            )
        if cmd == "fault":
            if len(args) < 2:
                raise SimError("usage: fault cooling|noresponse|sensor <target> [sensor]")
            kind = {"cooling": "not_cooling", "noresponse": "not_responding",
                    "sensor": "sensor"}.get(args[0].lower(), args[0].lower())
            sim.set_fault(kind, args[1], args[2] if len(args) > 2 else None)
            return ""
        if cmd == "clear":
            sim.clear_faults(args[0] if args else None)
            return ""
        if cmd in ("remote", "cmd"):
            if len(args) < 2:
                raise SimError(f"usage: {cmd} <AC> on|off|<temp>")
            value = args[1].lower()
            if value in ("on", "off"):
                action, setpoint = value, None
            else:
                try:
                    action, setpoint = "set", float(value)
                except ValueError:
                    raise SimError("value must be on, off or a temperature") from None
            if cmd == "remote":
                sim.remote(args[0], action, setpoint)
            else:
                channel = args[2].lower() if len(args) > 2 else "ir"
                sim.command(args[0], action, setpoint=setpoint, channel=channel)
            return ""
        if cmd in ("leave", "back"):
            if not args:
                raise SimError(f"usage: {cmd} <room>")
            getattr(sim, cmd)(args[0])
            return ""
        if cmd == "backup":
            room = sim.get_room(args[0])
            return sim.backups[room.id].describe(sim.clock)
        if cmd == "speed":
            control["speed"] = float(args[0])
            return f"speed = {control['speed']:g} simulated minutes per second"
        if cmd == "pause":
            control["paused"] = True
            return "paused"
        if cmd == "resume":
            control["paused"] = False
            return "running"
        if cmd in ("quit", "exit"):
            control["quit"] = True
            return "stopping..."
        return f"unknown command '{cmd}'. Type help"
    except (SimError, IndexError, ValueError) as e:
        return f"error: {e}"


# ---------- sending readings to the server ----------

def _json_or_empty(data):
    try:
        return json.loads(data or b"{}")
    except ValueError:
        return {}


class Sender(threading.Thread):
    """Sends readings in the background so a slow/missing server never stops the simulation."""

    def __init__(self, url, log_file=None, enabled=True, on_answer=None, device_secret=None):
        super().__init__(daemon=True)
        self.url = url
        self.device_secret = device_secret  # each room's key is derived from it, like the server does (#114)
        self.device_keys = load_backend_module("aklima_device_keys", "device_keys.py") if device_secret else None
        self.on_answer = on_answer  # on_answer(message, answer): the server answered one message
        self.enabled = enabled
        self.log_file = log_file
        self.queue = queue.Queue()
        self.sent = 0
        self.failed_batches = 0
        self.server_ok = None  # None = not tried yet
        self.last_try = 0.0

    def run(self):
        while True:
            batch = self.queue.get()
            if self.log_file:
                for msg in batch:
                    self.log_file.write(json.dumps(msg, ensure_ascii=False) + "\n")
                self.log_file.flush()
            if self.enabled:
                self._send(batch)
            self.queue.task_done()

    def _send(self, batch):
        # While the server is down, try again at most every 5 real seconds.
        if self.server_ok is False and time.monotonic() - self.last_try < 5:
            self.failed_batches += 1
            return
        self.last_try = time.monotonic()
        for msg in batch:
            data = json.dumps(msg).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if self.device_keys:
                headers[self.device_keys.KEY_HEADER] = self.device_keys.device_key(msg["room_id"], self.device_secret)
            req = urllib.request.Request(self.url, data=data, method="POST", headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=3) as res:
                    answer = res.read()
                self.sent += 1
                if self.on_answer:
                    self.on_answer(msg, _json_or_empty(answer))
            except (urllib.error.URLError, OSError) as e:
                # One failure = the server is down or has no such endpoint yet. Skip the batch.
                self.failed_batches += 1
                if self.server_ok is not False:
                    print(f"\n[!] Cannot send readings to {self.url}: {e}. "
                          f"Will keep trying every 5 minutes. (401 = the server's and the simulator's "
                          f"AKLIMA_DEVICE_SECRET differ or are missing)", flush=True)
                self.server_ok = False
                return
        if self.server_ok is False:
            print(f"\n[ok] Server reachable again: {self.url}", flush=True)
        self.server_ok = True


# ---------- HTTP API: the server talks to the "room controllers" here ----------

def make_handler(sim, lock, control, room_key):
    """room_key(room_id) -> the command key of that room, or None: then every command is refused (#115).

    /faults and /console only exist in the simulator (a real controller has no such thing), so they stay open.
    """
    rooms = {room_id: RoomCommands() for room_id in sim.rooms}

    def signature_error(body, raw, headers):
        try:
            room_id = sim.get_ac(str(body["ac_id"])).room_id
        except (SimError, KeyError, TypeError):
            return "unknown AC, so there is no key to check"
        return rooms[room_id].error(room_key(room_id), headers, raw)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # keep the console clean

        def _reply(self, code, body):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _raw_body(self):
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def do_GET(self):
            with lock:
                if self.path == "/state":
                    return self._reply(200, sim.state())
                if self.path == "/faults":
                    return self._reply(200, sim.active_faults())
            self._reply(404, {"error": "not found"})

        def do_POST(self):
            try:
                raw = self._raw_body()
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                return self._reply(400, {"error": "body must be JSON"})
            try:
                with lock:
                    if self.path == "/command":
                        error = signature_error(body, raw, self.headers)
                        if error:
                            return self._reply(401, {"error": error})
                        result = sim.command(
                            body["ac_id"], body["action"],
                            setpoint=body.get("setpoint"), mode=body.get("mode"),
                            channel=body.get("channel", "ir"),
                        )
                        return self._reply(200, result)
                    if self.path == "/faults":
                        sim.set_fault(body["type"], body["target"], body.get("sensor"))
                        return self._reply(200, sim.active_faults())
                    if self.path == "/faults/clear":
                        sim.clear_faults(body.get("target"))
                        return self._reply(200, sim.active_faults())
                    if self.path == "/console":
                        out = run_command(sim, body.get("command", ""), control)
                        return self._reply(200, {"output": out})
            except KeyError as e:
                return self._reply(400, {"error": f"missing field {e}"})
            except SimError as e:
                return self._reply(400, {"error": str(e)})
            self._reply(404, {"error": "not found"})

    return Handler


# ---------- main loop ----------

def console_thread(sim, lock, control):
    while not control["quit"]:
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            return
        with lock:
            out = run_command(sim, line, control)
        if out:
            print(out, flush=True)


def flush_events(sim, quiet):
    for t, text in sim.events:
        important = text.startswith(("FAULT", "server", "backup", "faults cleared", "all faults"))
        if not quiet or important:
            print(f"[{t}] {text}", flush=True)
    sim.events.clear()


def parse_at(items):
    """--at "09:30 fault cooling 101-A"  ->  [(570, "fault cooling 101-A")]"""
    out = []
    for item in items or []:
        when, _, command = item.strip().partition(" ")
        out.append((hhmm_to_min(when), command))
    return sorted(out)


def main(argv=None):
    p = argparse.ArgumentParser(description="Aklima room simulator (issue #3)")
    # 127.0.0.1 ולא localhost: ב-Windows כל שליחה ל-localhost מחכה כשתי שניות לפני שהיא מצליחה
    p.add_argument("--server", default="http://127.0.0.1:8000/api/sensors/readings",
                   help="where to POST the readings")
    p.add_argument("--no-send", action="store_true", help="do not send to the server")
    p.add_argument("--device-secret", default=os.environ.get("AKLIMA_DEVICE_SECRET"),
                   help="the server's AKLIMA_DEVICE_SECRET (default: that environment variable); "
                        "each room sends the key the server derives from it")
    p.add_argument("--log", help="also save every reading to this file (JSON lines)")
    p.add_argument("--port", type=int, default=8100, help="port for commands from the server")
    p.add_argument("--start", default="07:00", help="simulated start time (HH:MM)")
    p.add_argument("--end", default="23:00", help="simulated end time (HH:MM)")
    p.add_argument("--speed", type=float, default=60,
                   help="simulated minutes per real second (0 = as fast as possible)")
    p.add_argument("--seed", type=int, default=1, help="same seed = same day")
    p.add_argument("--outside-min", type=float, default=24.0)
    p.add_argument("--outside-max", type=float, default=33.0)
    p.add_argument("--schedule", help="JSON file with lessons per room (see README)")
    p.add_argument("--demo", action="store_true",
                   help="the 38 made-up rooms (with: python -m db.seed --demo) instead of the real ACs")
    p.add_argument("--at", action="append", metavar='"HH:MM command"',
                   help='run a command at a simulated time, e.g. --at "09:30 fault cooling 101-A"')
    p.add_argument("--quiet", action="store_true", help="hide remote events, show only important ones")
    p.add_argument("--planned-hardware", action="store_true",
                   help="real rooms with the planned contactors and current meters "
                        "(with: python -m db.seed --planned-hardware)")
    p.add_argument("--no-console", action="store_true", help="do not read commands from the keyboard")
    args = p.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    data = "demo" if args.demo else "real_planned" if args.planned_hardware else "real"
    schedule = None
    if args.schedule:
        from rooms import build_rooms
        schedule = load_schedule_file(args.schedule, build_rooms(data))

    sim = Simulation(make_start(args.start), seed=args.seed, outside_min=args.outside_min,
                     outside_max=args.outside_max, schedule=schedule, data=data)
    end_min = hhmm_to_min(args.end)
    scripted = parse_at(args.at)
    lock = threading.Lock()
    control = {"speed": args.speed, "paused": False, "quit": False}

    log_file = open(args.log, "a", encoding="utf-8") if args.log else None
    def on_answer(msg, answer):
        with lock:
            sim.server_answered(msg, answer)

    sender = Sender(args.server, log_file, enabled=not args.no_send, on_answer=on_answer,
                    device_secret=args.device_secret)
    sender.start()

    def room_key(room_id):
        return sender.device_keys.command_key(room_id, args.device_secret) if args.device_secret else None

    http = None
    if args.port:
        try:
            http = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(sim, lock, control, room_key))
            threading.Thread(target=http.serve_forever, daemon=True).start()
        except OSError as e:
            print(f"[!] Cannot open port {args.port} ({e}). Commands over HTTP are off.")

    print(f"Aklima room simulator - {len(sim.rooms)} rooms, {len(sim.acs)} ACs ({data})")
    print(f"  simulated day {args.start} -> {args.end}, speed {args.speed:g} min/sec")
    print(f"  readings -> {'(not sent)' if args.no_send else args.server}")
    if http:
        print(f"  commands <- http://127.0.0.1:{args.port}  (POST /command, /faults, GET /state)")
        if not args.device_secret:
            print("  [!] no AKLIMA_DEVICE_SECRET: every command is refused (401)")
    if not args.no_console:
        print("  type 'help' for commands")
        threading.Thread(target=console_thread, args=(sim, lock, control), daemon=True).start()
    print(sim.summary_line(), flush=True)

    try:
        while not control["quit"] and sim.now_min() < end_min:
            if control["paused"]:
                time.sleep(0.2)
                continue
            with lock:
                sim.step()
                minute = sim.now_min()
                while scripted and scripted[0][0] <= minute:
                    _, command = scripted.pop(0)
                    out = run_command(sim, command, control)
                    if out:
                        print(f"[{sim.time_text()}] {command}: {out}")
                flush_events(sim, args.quiet)
                if minute % READING_EVERY_MIN == 0:
                    sender.queue.put(sim.readings())
                if minute % 60 == 0:
                    print(sim.summary_line(), flush=True)
            sender.queue.join()
            if control["speed"] > 0:
                time.sleep(1 / control["speed"])
    except KeyboardInterrupt:
        pass

    sender.queue.join()
    print(f"\nDone at {sim.time_text()}. Readings sent: {sender.sent}"
          + ("" if args.no_send else f", failed batches: {sender.failed_batches}"))
    print(sim.summary_line())
    if http:
        http.shutdown()
    if log_file:
        log_file.close()


if __name__ == "__main__":
    main()
