from fastapi import APIRouter, Depends, HTTPException

from auth.current_user import get_current_user
from auth.permissions import can_control_room, can_see_room, visible_rooms_sql
from db.database import connect

router = APIRouter(prefix="/api/rooms", tags=["rooms"])


def room_out(user, room):
    return {
        "id": room["id"],
        "floor": room["floor"],
        "grade_id": room["grade_id"],
        "is_computer_room": bool(room["is_computer_room"]),
        "can_control": can_control_room(user, room),
    }


@router.get("")
def list_rooms(user=Depends(get_current_user)):
    sql, params = visible_rooms_sql(user)
    with connect() as conn:
        rooms = conn.execute(sql, params).fetchall()
    return [room_out(user, r) for r in rooms]


@router.get("/{room_id}")
def get_room(room_id: str, user=Depends(get_current_user)):
    with connect() as conn:
        room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if room is None:
        raise HTTPException(status_code=404, detail="החדר לא נמצא")
    if not can_see_room(user, room):
        raise HTTPException(status_code=403, detail="אין הרשאה לחדר הזה")
    return room_out(user, room)
