"""כרטיס מזגן וייבוא מ-Excel (אישיו #34, FR-22), ועריכה והוספה (אישיו #35).

אב הבית וההנהלה רואים הכול, מזכירה רואה רק את המזגנים של השנתון שלה.
רק אב הבית מייבא, עורך ומוסיף.
"""

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from starlette.datastructures import UploadFile

from ac_cards import CardError, create_ac, update_ac
from ac_import import ImportFailed, import_acs
from auth.current_user import get_current_user
from auth.permissions import CARETAKER, MANAGEMENT, can_see_room
from db.database import connect
from decision_log import get_work_hours
from faults import STATUS_LABELS, get_history, list_faults
from replacement import reasons_for, replacement_report

MAX_FILE_BYTES = 5 * 1024 * 1024
# כדי שב-/docs יופיע כפתור לבחירת קובץ
UPLOAD_DOCS = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["file"], "properties": {"file": {"type": "string", "format": "binary"}}}}}}}

# HTTPBearer רק מוסיף את הכפתור Authorize ב-/docs. הבדיקה עצמה ב-get_current_user.
router = APIRouter(prefix="/api/acs", tags=["acs"], dependencies=[Depends(HTTPBearer(auto_error=False))])


@router.get("")
def list_acs(user=Depends(get_current_user)):
    """כל המזגנים שמותר לראות."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT a.id, a.tag, a.room_id, a.is_main, a.status, r.floor, r.grade_id "
            "FROM acs a JOIN rooms r ON r.id = a.room_id ORDER BY a.room_id, a.is_main DESC, a.id"
        ).fetchall()
    return [
        {"id": r["id"], "tag": r["tag"], "room_id": r["room_id"], "floor": r["floor"],
         "is_main": bool(r["is_main"]), "status": r["status"]}
        for r in rows if can_see_room(user, r)
    ]


def _import(file):
    try:
        with connect() as conn:
            return import_acs(conn, file)
    except ImportFailed as e:
        return JSONResponse(status_code=400, content={"detail": str(e), "errors": e.errors})


@router.post("/import", openapi_extra=UPLOAD_DOCS)
async def import_file(request: Request, user=Depends(get_current_user)):
    """ייבוא קובץ Excel. אם יש שגיאות: 400 עם הרשימה, ושום דבר לא נשמר.

    הקובץ נקרא כאן ולא כפרמטר, כדי לבדוק הרשאה וגודל לפני שהשרת קולט אותו.
    """
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית יכול לייבא מזגנים")
    length = request.headers.get("content-length", "")
    if not length.isdecimal():
        raise HTTPException(status_code=411, detail="חסר גודל הקובץ בבקשה")
    if int(length) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="הקובץ גדול מדי. אפשר עד 5MB")
    async with request.form(max_files=1) as form:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise HTTPException(status_code=422, detail="צריך לצרף קובץ בשדה file")
        return await run_in_threadpool(_import, file.file)


def _faults(conn, ac_id):
    """כל התקלות של המזגן עם הסטטוסים שלהן, מהחדש לישן."""
    faults = list_faults(conn, ac_id=ac_id, include_closed=True, limit=1000)
    faults.sort(key=lambda f: (f["opened_at"], f["id"]), reverse=True)
    def with_labels(history):
        return [{**h, "to_label": STATUS_LABELS.get(h["to_status"], h["to_status"])} for h in history]

    return [{**f, "history": with_labels(get_history(conn, f["id"])[::-1])} for f in faults]


def _only_caretaker(user):
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית יכול לערוך כרטיסי מזגנים")


@router.post("", status_code=201)
def add_ac(data: dict = Body(...), user=Depends(get_current_user)):
    """מזגן חדש. room_id חובה. בלי tag, נבחר התג הפנוי הבא בחדר. מחזירה את הכרטיס."""
    _only_caretaker(user)
    try:
        with connect() as conn:
            tag = create_ac(conn, data)
    except CardError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return ac_card(tag, user)


@router.put("/{tag}")
def edit_ac(tag: str, data: dict = Body(...), user=Depends(get_current_user)):
    """עריכת הכרטיס. נשלחים רק השדות שמשתנים. מחזירה את הכרטיס המעודכן."""
    _only_caretaker(user)
    try:
        with connect() as conn:
            tag = update_ac(conn, tag, data)
    except CardError as e:
        status = 404 if str(e) == "המזגן לא נמצא" else 400
        raise HTTPException(status_code=status, detail=str(e)) from None
    return ac_card(tag, user)


@router.get("/replacements")
def replacements(user=Depends(get_current_user)):
    """דוח המזגנים שמומלץ להחליף (#47), לאב הבית ולהנהלה."""
    if user["role"] not in (CARETAKER, MANAGEMENT):
        raise HTTPException(status_code=403, detail="הדוח מוצג לאב הבית ולהנהלה")
    with connect() as conn:
        return replacement_report(conn)


@router.get("/{tag}")
def ac_card(tag: str, user=Depends(get_current_user)):
    """הכרטיס של מזגן אחד, לפי התג שעל המדבקה (AC-101-1)."""
    with connect() as conn:
        ac = conn.execute(
            "SELECT a.*, r.floor, r.grade_id FROM acs a JOIN rooms r ON r.id = a.room_id WHERE a.tag = ?",
            (tag.strip().upper(),),
        ).fetchone()
        if ac is None:
            raise HTTPException(status_code=404, detail="המזגן לא נמצא")
        if not can_see_room(user, ac):
            raise HTTPException(status_code=403, detail="אין הרשאה לחדר הזה")

        hours = get_work_hours(conn, ac_id=ac["id"])[0]  # כולל הזמן של מזגן שדולק עכשיו
        repairs = conn.execute(
            "SELECT id, fault_id, date, work_done, cost, technician FROM repairs "
            "WHERE ac_id = ? ORDER BY date DESC, id DESC", (ac["id"],)
        ).fetchall()
        cleanings = conn.execute(
            "SELECT c.id, c.date, c.work_hours_at_cleaning, u.name AS recorded_by FROM cleanings c "
            "LEFT JOIN users u ON u.id = c.recorded_by WHERE c.ac_id = ? ORDER BY c.date DESC, c.id DESC",
            (ac["id"],),
        ).fetchall()
        return {
            "can_edit": user["role"] == CARETAKER,
            **{key: ac[key] for key in ("id", "tag", "room_id", "floor", "position_in_room", "manufacturer",
                                        "model", "year", "power_kw", "control_method", "status", "added_at")},
            **{key: bool(ac[key]) for key in ("is_new", "is_main", "can_remote_power", "has_current_sensor")},
            "work_hours": hours["work_hours"],
            "hours_since_cleaning": hours["hours_since_cleaning"],
            "last_cleaning": cleanings[0]["date"] if cleanings else None,
            "faults": _faults(conn, ac["id"]),
            "repairs": [dict(r) for r in repairs],
            "cleanings": [dict(c) for c in cleanings],
            "replacement_reasons": reasons_for(conn, ac),
        }
