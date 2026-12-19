from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.current_user import get_current_user
from auth.permissions import visible_rooms_sql
from commands import process_reading
from computer_room_protection import run_computer_room_protection
from empty_room import run_empty_room
from db.database import connect
from night_shutdown import run_night_shutdown
from offline_backup import backup_settings, record_offline_actions
from precooling import run_precooling
from sensor_readings import ReadingError, controllers_status, save_message
from timetable import run_timetable_sync

router = APIRouter(prefix="/api/sensors", tags=["sensors"])


class AcReading(BaseModel):
    ac_id: str
    temp_near_ac: Optional[float] = None
    current_amps: Optional[float] = None


class RoomMessage(BaseModel):
    controller_id: Optional[str] = None
    command_url: Optional[str] = None
    room_id: str
    timestamp: str
    presence: Optional[bool] = None
    room_temp: Optional[float] = None
    acs: list[AcReading] = []
    # מה שהרכיב עשה לבד כשהשרת לא היה זמין (אישיו #16). פריט לא תקין לא נרשם
    offline_actions: list = []


@router.post("/readings")
def receive_readings(message: RoomMessage):
    try:
        with connect() as conn:
            saved = save_message(conn, message.model_dump())
            timetable = run_timetable_sync(conn, message.timestamp)  # לפני ההחלטות, כדי שיראו את המערכת העדכנית
            # לפני process_reading: כיבוי של הרכיב לא ייראה כמו שינוי בשלט
            offline = record_offline_actions(conn, message.room_id, message.offline_actions, message.timestamp)
            checks = process_reading(conn, message.room_id, message.timestamp)
            night = run_night_shutdown(conn, message.timestamp)
            protection = run_computer_room_protection(conn, message.room_id, message.timestamp)
            empty_room = run_empty_room(conn, message.room_id, message.timestamp)
            precooling = run_precooling(conn, message.room_id, message.timestamp)
            backup = backup_settings(conn, message.room_id, message.timestamp)
    except ReadingError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"saved": saved, **checks, "night_shutdown": night, "computer_room_protection": protection,
            "empty_room": empty_room, "timetable": timetable, "precooling": precooling,
            "offline_actions": offline, "backup": backup}


@router.get("/status")
def sensors_status(user=Depends(get_current_user)):
    sql, params = visible_rooms_sql(user)
    with connect() as conn:
        room_ids = [r["id"] for r in conn.execute(sql, params)]
        return controllers_status(conn, room_ids)
