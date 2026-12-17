"""מערכת השעות (אישיו #9): מצב הקבלה, וכפתור "לקבל עכשיו" לאב הבית."""

from datetime import datetime

from fastapi import APIRouter, Depends

from api.settings import require_caretaker
from auth.current_user import get_current_user
from db.database import connect
from timetable import sync_timetable, timetable_status

router = APIRouter(prefix="/api/timetable", tags=["timetable"])


@router.get("/status")
def get_status(user=Depends(get_current_user)):
    with connect() as conn:
        return timetable_status(conn)


@router.post("/sync")
def sync_now(user=Depends(require_caretaker)):
    with connect() as conn:
        return sync_timetable(conn, datetime.now())
