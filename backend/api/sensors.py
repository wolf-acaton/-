from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.current_user import get_current_user
from auth.permissions import visible_rooms_sql
from breaks import run_breaks
from cleaning import check_cleaning
from commands import process_reading
from computer_room_protection import run_computer_room_protection
from empty_room import run_empty_room
from fault_detection import run_fault_detection
from db.database import connect
from faults import send_overdue_reminders
from night_shutdown import run_night_shutdown
from offline_backup import backup_settings, record_offline_actions
from precooling import run_precooling
from remote_control import run_remote_rules
from repair_check import run_repair_check
from sensor_health import run_sensor_health
from sensor_readings import ReadingError, controllers_status, save_message
from weather import refresh_forecast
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
    # משיכת התחזית (פעם בשעה, עד כמה שניות ברשת) לפני שהמסד ננעל לכתיבה,
    # כדי שקריאות של חדרים אחרים לא ייכשלו בינתיים ב-"database is locked".
    with connect() as conn:
        refresh_forecast(conn)
    try:
        with connect() as conn:
            saved = save_message(conn, message.model_dump())
            timetable = run_timetable_sync(conn, message.timestamp)  # לפני ההחלטות, כדי שיראו את המערכת העדכנית
            # לפני process_reading: כיבוי של הרכיב לא ייראה כמו שינוי בשלט
            offline = record_offline_actions(conn, message.room_id, message.offline_actions, message.timestamp)
            checks = process_reading(conn, message.room_id, message.timestamp)
            repairs = run_repair_check(conn, message.room_id, message.timestamp)  # #45: בדיקה אחרי תיקון
            suspected = run_fault_detection(conn, message.room_id, message.timestamp)  # #32: חשד לתקלה
            night = run_night_shutdown(conn, message.timestamp)
            protection = run_computer_room_protection(conn, message.room_id, message.timestamp)
            empty_room = run_empty_room(conn, message.room_id, message.timestamp)
            breaks = run_breaks(conn, message.room_id, message.timestamp)
            remote = run_remote_rules(conn, message.room_id, message.timestamp)
            precooling = run_precooling(conn, message.room_id, message.timestamp)
            sensor_faults = run_sensor_health(conn, message.room_id, message.timestamp)
            cleaning = check_cleaning(conn, message.timestamp, message.room_id)
            backup = backup_settings(conn, message.room_id, message.timestamp)  # אחרון, כדי לשלוח את המצב אחרי כל הכללים
    except ReadingError as e:
        raise HTTPException(status_code=400, detail=str(e))
    with connect() as conn:  # טרנזקציה נפרדת: תקלה בתזכורות לא מבטלת את שמירת הקריאה
        send_overdue_reminders(conn)
    return {"saved": saved, **checks, "night_shutdown": night, "computer_room_protection": protection,
            "empty_room": empty_room, "breaks": breaks, "remote_rules": remote, "timetable": timetable,
            "precooling": precooling, "sensor_faults": sensor_faults, "fault_suspects": suspected,
            "cleaning_alerts": cleaning, "repair_checks": repairs,
            "offline_actions": offline, "backup": backup}


@router.get("/status")
def sensors_status(user=Depends(get_current_user)):
    sql, params = visible_rooms_sql(user)
    with connect() as conn:
        room_ids = [r["id"] for r in conn.execute(sql, params)]
        return controllers_status(conn, room_ids)
