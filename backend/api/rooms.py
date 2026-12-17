from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from api.settings import read_setting
from auth.current_user import get_current_user
from auth.permissions import can_control_room, can_see_room, visible_rooms_sql
from db.database import connect
from room_state import room_state, rooms_state

router = APIRouter(prefix="/api", tags=["rooms"])


def room_out(user, room, state):
    """החדר כמו שהממשק מקבל אותו: המצב העדכני + האם מותר לשלוט בו."""
    return {**state, "can_control": can_control_room(user, room)}


def _visible_rooms(conn, user, floor=None):
    sql, params = visible_rooms_sql(user)
    rooms = conn.execute(sql, params).fetchall()
    if floor is not None:
        rooms = [r for r in rooms if r["floor"] == floor]
    return rooms


def _room_for_user(conn, user, room_id):
    """החדר, אחרי בדיקה שהוא קיים ושמותר לראות אותו."""
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if room is None:
        raise HTTPException(status_code=404, detail="החדר לא נמצא")
    if not can_see_room(user, room):
        raise HTTPException(status_code=403, detail="אין הרשאה לחדר הזה")
    return room


@router.get("/rooms")
def list_rooms(floor: int | None = None, user=Depends(get_current_user)):
    """כל החדרים שמותר לראות, עם מצב המזגנים, נוכחות וטמפרטורה. ?floor=1 לקומה אחת."""
    with connect() as conn:
        rooms = _visible_rooms(conn, user, floor)
        states = rooms_state(conn, rooms)
    return [room_out(user, room, state) for room, state in zip(rooms, states)]


@router.get("/rooms/{room_id}")
def get_room(room_id: str, user=Depends(get_current_user)):
    with connect() as conn:
        room = _room_for_user(conn, user, room_id)
        state = room_state(conn, room)
    return room_out(user, room, state)


@router.get("/rooms/{room_id}/lessons")
def room_lessons(room_id: str, user=Depends(get_current_user)):
    """שיעורי היום בחדר, לפי שעה. כולל שיעורים שבוטלו."""
    with connect() as conn:
        _room_for_user(conn, user, room_id)
        rows = conn.execute(
            "SELECT id, start_time, end_time, subject, is_cancelled FROM lessons "
            "WHERE room_id = ? AND date = ? ORDER BY start_time, id",
            (room_id, date.today().isoformat()),
        ).fetchall()
    return [{**dict(r), "is_cancelled": bool(r["is_cancelled"])} for r in rows]


@router.get("/floors")
def list_floors(user=Depends(get_current_user)):
    """הקומות שמותר לראות, עם סיכום קצר לכל קומה (בשביל מפת הקומות).

    empty_rooms_cost_per_hour: כמה ₪ לשעה עולים עכשיו המזגנים שדולקים בחדרים ריקים (FR-30, אישיו #31).
    חדר שהחיישנים שלו לא שלחו 15 דקות לא נספר: לא ידוע אם הוא ריק ואם המזגן עוד דולק.
    empty_rooms_acs_without_power: מזגנים כאלה שחסר להם הספק, ולכן הם לא בסכום.
    """
    with connect() as conn:
        rooms = _visible_rooms(conn, user)
        states = rooms_state(conn, rooms)
        kwh_price = read_setting(conn, "kwh_price")
    floors = {}
    for s in states:
        f = floors.setdefault(s["floor"], {
            "floor": s["floor"], "rooms": 0, "occupied": 0, "acs_running": 0,
            "acs_running_in_empty_rooms": 0, "empty_rooms_cost_per_hour": 0.0,
            "empty_rooms_acs_without_power": 0,
        })
        f["rooms"] += 1
        f["occupied"] += 1 if s["presence"] else 0
        f["acs_running"] += s["acs_running"]
        if s["presence"] is False and not s["sensors_stale"]:
            running = [a for a in s["acs"] if a["running"]]
            f["acs_running_in_empty_rooms"] += len(running)
            f["empty_rooms_cost_per_hour"] += kwh_price * sum(a["power_kw"] or 0 for a in running)
            f["empty_rooms_acs_without_power"] += sum(1 for a in running if a["power_kw"] is None)
    return [floors[k] for k in sorted(floors)]
