"""תחזית מזג האוויר (אישיו #20): מה המערכת יודעת על היום ועל מחר, ומתי עודכן לאחרונה."""

from datetime import timedelta

from fastapi import APIRouter, Depends

from api.settings import read_rule
from auth.current_user import get_current_user
from db.database import connect
from precool_learning import is_enabled, room_comparison
from precooling import precool_plan
from sensor_readings import current_time
from weather import LOCATION_NAME, forecast_for, last_attempt, outside_temp_at

router = APIRouter(prefix="/api", tags=["weather"])


@router.get("/weather")
def get_weather(user=Depends(get_current_user)):
    """התחזית לפי שעות להיום ולמחר (לפי השעון של המערכת), הטמפרטורה בחוץ עכשיו, והניסיון האחרון למשוך תחזית.

    outside_now: הטמפרטורה בחוץ בשעה הנוכחית לפי השעון של המערכת (לפס העליון במסכים, #108). None כשאין תחזית.
    """
    with connect() as conn:
        now = current_time(conn)
        today = now.date()
        outside_now = outside_temp_at(conn, now)
        hours = [dict(r) for day in (today, today + timedelta(days=1)) for r in forecast_for(conn, day)]
        last = last_attempt(conn)
    return {
        "location": LOCATION_NAME,
        "outside_now": outside_now,
        "hours": hours,
        "last_fetch": None if last is None else
        {"attempted_at": last["attempted_at"], "ok": bool(last["ok"]), "message": last["message"]},
    }


@router.get("/precool-learning")
def get_precool_learning(user=Depends(get_current_user)):
    """לכל חדר: כמה דקות לפני השיעור הוא צריך לפי מה שלמד, מול הזמן הקבוע של היום (אישיו #103).

    הזמן הקבוע הוא של הכלל שחל לפי התחזית עכשיו; כשאין קירור מראש היום (קריר או בלי תחזית) מציגים את BR-02.
    """
    with connect() as conn:
        plan = precool_plan(conn, outside_temp_at(conn, current_time(conn)))
        fixed = plan[2] if plan else read_rule(conn, "BR-02")["params"]["minutes_before"]
        return {"enabled": is_enabled(conn), "precool_today": plan is not None,
                "rooms": room_comparison(conn, fixed)}
