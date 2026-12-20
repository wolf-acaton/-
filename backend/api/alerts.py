from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from alerts import (EMPTY_ROOM, EMPTY_ROOM_MINUTES_TO_OFF, RESPONSE_RULES, alerts_for_user, is_urgent_type,
                    mark_read, same_event_ids, set_outcome, unread_count)
from auth.current_user import get_current_user
from auth.permissions import can_control_room
from commands import monitoring_only, send_command
from db.database import connect
from room_state import room_state

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


def alert_out(row):
    needs_response = row["type"] in RESPONSE_RULES and not row["outcome"]
    countdown = needs_response and row["type"] == EMPTY_ROOM  # רק כשהמערכת באמת תכבה לבד
    return {
        "id": row["id"],
        "timestamp": row["timestamp"],
        "type": row["type"],
        "room_id": row["room_id"],
        "ac_id": row["ac_id"],
        "message": row["message"],
        "outcome": row["outcome"],
        "is_read": bool(row["is_read"]),
        "is_evening": bool(row["is_evening"]),
        "is_urgent": bool(row["is_urgent"]),
        "is_urgent_type": is_urgent_type(row["type"], row["is_urgent"]),  # חלון, התראת דפדפן ומייל (#120, #121)
        "needs_response": needs_response,
        "countdown_minutes": EMPTY_ROOM_MINUTES_TO_OFF if countdown else None,
    }


class Response(BaseModel):
    choice: Literal["turn_off", "keep_on"]


@router.get("")
def list_alerts(unread: bool = False, limit: int = 100, user=Depends(get_current_user)):
    limit = max(1, min(limit, 500))
    with connect() as conn:
        rows = alerts_for_user(conn, user["id"], unread_only=unread, limit=limit)
    return [alert_out(r) for r in rows]


@router.get("/unread-count")
def get_unread_count(user=Depends(get_current_user)):
    with connect() as conn:
        return {"unread": unread_count(conn, user["id"])}


@router.post("/{alert_id}/read")
def read_alert(alert_id: int, user=Depends(get_current_user)):
    with connect() as conn:
        if not mark_read(conn, alert_id, user["id"]):
            raise HTTPException(status_code=404, detail="ההתראה לא נמצאה")
    return {"ok": True}


@router.post("/{alert_id}/respond")
def respond_to_alert(alert_id: int, body: Response, user=Depends(get_current_user)):
    with connect() as conn:
        alert = conn.execute(
            "SELECT * FROM alerts WHERE id = ? AND recipient_user_id = ?", (alert_id, user["id"])
        ).fetchone()
        if alert is None:
            raise HTTPException(status_code=404, detail="ההתראה לא נמצאה")
        if alert["type"] not in RESPONSE_RULES:
            raise HTTPException(status_code=400, detail="אפשר להגיב רק להתראת חדר ריק")
        if alert["outcome"]:
            raise HTTPException(status_code=409, detail=f"כבר טופל: {alert['outcome']}")
        room = conn.execute("SELECT * FROM rooms WHERE id = ?", (alert["room_id"],)).fetchone()
        if room is None or not can_control_room(user, room):
            raise HTTPException(status_code=403, detail="אין הרשאה לשלוט בחדר הזה")

        turned_off, not_delivered = [], []
        if body.choice == "turn_off":
            monitoring = monitoring_only(conn)
            for ac in room_state(conn, room)["acs"]:
                if ac["running"]:
                    result = send_command(conn, ac["id"], "off", "כיבוי עכשיו מהתראת חדר ריק",
                                          source="dashboard", rule_code=RESPONSE_RULES[alert["type"]], user_id=user["id"])
                    (turned_off if result["delivered"] else not_delivered).append(ac["id"])
            if monitoring:
                outcome = f"{user['name']} בחרה לכבות, אבל המערכת במצב \"מעקב בלבד\" ולא שלחה פקודה"
            elif not_delivered:
                outcome = (f"{user['name']} בחרה לכבות, אבל הרכיב בחדר לא ענה "
                           f"({', '.join(not_delivered)}). כדאי לבדוק בחדר")
            else:
                outcome = f"כובה עכשיו על ידי {user['name']}"
        else:
            outcome = f"הושאר פועל על ידי {user['name']}"

        set_outcome(conn, same_event_ids(conn, alert), outcome)
        mark_read(conn, alert_id, user["id"])
        updated = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
    return {"alert": alert_out(updated), "turned_off": turned_off}
