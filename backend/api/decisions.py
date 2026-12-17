"""יומן החלטות ושעות עבודה (אישיו #7): כתובות לקריאה מהממשק.

צריך להיות מחוברת. אב הבית וההנהלה רואים הכול, מזכירה רואה רק את החדרים של השנתון שלה.
"""

from fastapi import APIRouter, Depends, HTTPException

from auth.current_user import get_current_user
from auth.permissions import SECRETARY, can_see_room
from db.database import connect
from decision_log import DecisionError, get_decisions, get_work_hours

router = APIRouter(prefix="/api", tags=["decisions"])


def _grade_filter(user):
    """מזכירה: רק השנתון שלה. אחרות: בלי הגבלה."""
    if user["role"] != SECRETARY:
        return None
    return user["grade_id"] if user["grade_id"] is not None else -1  # מזכירה בלי שנתון לא רואה כלום


def _check_room(conn, user, room_id=None, ac_id=None):
    """בודקת שהחדר (או החדר של המזגן) קיים ושמותר לראות אותו."""
    if ac_id is not None:
        row = conn.execute("SELECT r.* FROM acs a JOIN rooms r ON r.id = a.room_id WHERE a.id = ?",
                           (ac_id,)).fetchone()
        missing = "המזגן לא נמצא"
    else:
        row = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        missing = "החדר לא נמצא"
    if row is None:
        raise HTTPException(status_code=404, detail=missing)
    if not can_see_room(user, row):
        raise HTTPException(status_code=403, detail="אין הרשאה לחדר הזה")


@router.get("/decisions")
def list_decisions(ac_id: str | None = None, room_id: str | None = None, source: str | None = None,
                   since: str | None = None, until: str | None = None, limit: int = 100,
                   user=Depends(get_current_user)):
    """היומן, מהחדש לישן. אפשר לסנן לפי מזגן, חדר, מקור וזמנים."""
    with connect() as conn:
        if ac_id is not None or room_id is not None:
            _check_room(conn, user, room_id=room_id, ac_id=ac_id)
        return get_decisions(conn, ac_id=ac_id, room_id=room_id, source=source, since=since,
                             until=until, limit=max(1, min(limit, 1000)),
                             grade_id=_grade_filter(user))


@router.get("/work-hours")
def all_work_hours(user=Depends(get_current_user)):
    """שעות העבודה של כל המזגנים שמותר לראות."""
    with connect() as conn:
        return get_work_hours(conn, grade_id=_grade_filter(user))


@router.get("/acs/{ac_id}/work-hours")
def ac_work_hours(ac_id: str, user=Depends(get_current_user)):
    """שעות העבודה של מזגן אחד."""
    with connect() as conn:
        _check_room(conn, user, ac_id=ac_id)
        try:
            return get_work_hours(conn, ac_id=ac_id)[0]
        except DecisionError as e:
            raise HTTPException(status_code=404, detail=str(e)) from None
