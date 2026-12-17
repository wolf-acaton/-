"""עדכון חי (אישיו #12): WebSocket שדוחף למסך כל שינוי בחדרים.

המסך מתחבר אל:   ws://localhost:8000/api/live?token=<הטוקן מההתחברות>
(דפדפן לא יכול לשלוח כותרות ב-WebSocket, לכן הטוקן עובר בכתובת.)

מה המסך מקבל:
  {"type": "snapshot", "rooms": [...]}       מיד אחרי החיבור: כל החדרים שמותר לראות
  {"type": "room_update", "room": {...}}     בכל פעם שמשהו בחדר השתנה
  {"type": "alert", "alert": {...}}          התראה חדשה למשתמשת המחוברת (אישיו #25). התראות ערב לא נשלחות כאן

איך השרת יודע שמשהו השתנה: כל שנייה (כל עוד מישהי מחוברת) הוא מחשב את מצב החדרים
ומשווה לפעם הקודמת. כך כל שינוי מגיע למסך תוך שנייה–שתיים, לא משנה מי שינה את המסד:
קריאת חיישן מהסימולטור, החלטה של "המוח", פקודה מהלוח או סקריפט.
"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse

from auth.current_user import user_from_token
from auth.permissions import can_control_room, can_see_room
from api.alerts import alert_out
from db.database import connect
from room_state import rooms_state

router = APIRouter(prefix="/api", tags=["live"])

POLL_SECONDS = 1.0
VIEWER_FILE = Path(__file__).with_name("live_viewer.html")


def _all_room_states():
    with connect() as conn:
        rooms = conn.execute("SELECT * FROM rooms ORDER BY id").fetchall()
        return {s["id"]: s for s in rooms_state(conn, rooms)}


def _last_alert_id():
    with connect() as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM alerts").fetchone()["m"]


def _new_alerts(after_id):
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM alerts WHERE id > ? ORDER BY id", (after_id,)
        )]


def _for_user(user, state):
    """המצב של חדר כמו שהמשתמשת הזאת רואה אותו (או None אם אסור לה)."""
    if not can_see_room(user, state):
        return None
    return {**state, "can_control": can_control_room(user, state)}


class LiveHub:
    def __init__(self):
        self.clients = {}      # websocket -> user
        self.last = {}         # room_id -> state, מהבדיקה הקודמת
        self.last_alert_id = 0
        self.task = None

    async def connect(self, ws, user):
        states = await run_in_threadpool(_all_room_states)
        if not self.clients:
            self.last = states
            self.last_alert_id = await run_in_threadpool(_last_alert_id)
        self.clients[ws] = user
        rooms = [r for r in (_for_user(user, s) for s in states.values()) if r]
        await ws.send_json({"type": "snapshot", "rooms": rooms})
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._watch())

    def disconnect(self, ws):
        self.clients.pop(ws, None)

    async def _watch(self):
        while self.clients:
            await asyncio.sleep(POLL_SECONDS)
            try:
                states = await run_in_threadpool(_all_room_states)
            except Exception:  # המסד תפוס לרגע, ננסה שוב בסיבוב הבא
                continue
            changed = [s for room_id, s in states.items() if self.last.get(room_id) != s]
            self.last = states
            for state in changed:
                await self._send_room(state)
            try:
                alerts = await run_in_threadpool(_new_alerts, self.last_alert_id)
            except Exception:
                continue
            for alert in alerts:
                self.last_alert_id = max(self.last_alert_id, alert["id"])
                if not alert["is_evening"]:
                    await self._send_alert(alert)

    async def _send_room(self, state):
        for ws, user in list(self.clients.items()):
            room = _for_user(user, state)
            if room is None:
                continue
            try:
                await ws.send_json({"type": "room_update", "room": room})
            except Exception:
                self.disconnect(ws)

    async def _send_alert(self, alert):
        for ws, user in list(self.clients.items()):
            if alert["recipient_user_id"] != user["id"]:
                continue
            try:
                await ws.send_json({"type": "alert", "alert": alert_out(alert)})
            except Exception:
                self.disconnect(ws)


hub = LiveHub()


@router.websocket("/live")
async def live(ws: WebSocket, token: str = ""):
    user = await run_in_threadpool(user_from_token, token)
    if user is None:
        await ws.close(code=4401, reason="צריך להתחבר")
        return
    await ws.accept()
    await hub.connect(ws, user)
    try:
        while True:
            await ws.receive_text()   # המסך לא צריך לשלוח כלום; זה רק כדי לדעת מתי הוא התנתק
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(ws)


@router.get("/live/viewer", response_class=HTMLResponse, include_in_schema=False)
def live_viewer():
    """דף בדיקה פשוט שמראה את העדכון החי (לפיתוח בלבד, המסך האמיתי הוא באישיו #18)."""
    return VIEWER_FILE.read_text(encoding="utf-8")
