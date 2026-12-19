"""רשימת תקלות וסטטוסים (אישיו #19) והוספת תקלה על ידי אב הבית (אישיו #26, FR-18): כתובות לממשק.

ההרשאות נבדקות כאן בשרת (סעיף 6.4 באפיון, FR-23, FR-27):
- אב הבית: רואה את כל התקלות, ורק הוא מוסיף תקלה ומשנה סטטוס.
- מזכירה: רואה רק תקלות בחדרי השנתון שלה, לקריאה בלבד.
- הנהלה: רואה את כל התקלות, לקריאה בלבד.
"""

import datetime
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from auth.current_user import get_current_user
from auth.permissions import CARETAKER, MANAGEMENT, SECRETARY
from db.database import connect
from faults import (
    MAX_DESCRIPTION,
    MAX_NOTE,
    TRANSITIONS,
    USER_ACTIONS,
    FaultError,
    FaultNotFound,
    FaultPermissionError,
    FaultTransitionError,
    allowed_actions,
    apply_action,
    create_fault,
    get_fault,
    get_history,
    list_faults,
    record_repair,
)
from technician_message import build_message, can_prepare_message

router = APIRouter(prefix="/api/faults", tags=["faults"])

StatusName = Literal["suspect", "open", "in_progress", "fixed_testing", "closed"]
ActionName = Literal["confirm", "false_alarm", "start_work"]  # = USER_ACTIONS (נבדק בטסטים)

_NO_GRADE = -1  # מזכירה בלי שנתון לא רואה כלום


def _grade_filter(user):
    """None = רואה הכול (אב הבית, הנהלה). מזכירה: רק השנתון שלה. תפקיד אחר: כלום."""
    if user["role"] in (CARETAKER, MANAGEMENT):
        return None
    if user["role"] == SECRETARY and user["grade_id"] is not None:
        return user["grade_id"]
    return _NO_GRADE


def _with_actions(fault, user):
    can_edit = user["role"] == CARETAKER
    return {
        **fault,
        "actions": allowed_actions(fault, user) if can_edit else [],
        "can_repair": can_edit and fault["status"] in TRANSITIONS["mark_fixed"]["from"],
        "can_prepare_message": can_edit and can_prepare_message(fault),
        "can_edit": can_edit,
    }


@contextmanager
def _http_errors():
    """הופכת שגיאות של faults.py לתשובות של השרת, עם ההודעה בעברית."""
    try:
        yield
    except FaultNotFound:
        raise HTTPException(status_code=404, detail="התקלה לא נמצאה") from None
    except FaultPermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except FaultTransitionError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except FaultError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


def _with_history(conn, fault, user):
    """התקלה כמו בכתובת של תקלה אחת: עם הכפתורים והיסטוריית הסטטוסים."""
    return {**_with_actions(fault, user), "history": get_history(conn, fault["id"])}


class NewFaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ac_id: str = Field(min_length=1, max_length=20)
    description: str = Field(max_length=MAX_DESCRIPTION)


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ActionName
    note: str | None = Field(default=None, max_length=MAX_NOTE)


class RepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    work_done: str
    cost: float | None = None
    technician: str | None = None
    date: datetime.date | None = None  # ברירת מחדל: היום


@router.get("")
def get_faults(
    status: StatusName | None = None,
    kind: Literal["ac", "sensor"] | None = None,
    room_id: str | None = Query(default=None, max_length=20),
    ac_id: str | None = Query(default=None, max_length=20),
    include_closed: bool = False,
    limit: int = 200,
    user=Depends(get_current_user),
):
    """התקלות שמותר לראות. ברירת מחדל: רק פעילות. ?include_closed=true גם סגורות, ?status=open לסטטוס אחד."""
    with connect() as conn:
        faults = list_faults(conn, grade_id=_grade_filter(user), status=status, kind=kind,
                             room_id=room_id, ac_id=ac_id, include_closed=include_closed,
                             limit=max(1, min(limit, 1000)))
    return [_with_actions(f, user) for f in faults]


@router.get("/{fault_id}")
def get_one_fault(fault_id: int, user=Depends(get_current_user)):
    """תקלה אחת עם היסטוריית הסטטוסים שלה."""
    with connect() as conn:
        fault = get_fault(conn, fault_id, grade_id=_grade_filter(user))
        if fault is None:
            # גם תקלה בחדר שאסור לראות מחזירה 404, כדי לא לחשוף שהיא קיימת
            raise HTTPException(status_code=404, detail="התקלה לא נמצאה")
        return _with_history(conn, fault, user)


@router.post("", status_code=201)
def post_fault(body: NewFaultRequest, user=Depends(get_current_user)):
    """אב הבית מוסיף תקלה שחיישן לא רואה (טפטוף, רעש, ריח): בוחר מזגן וכותב מה ראה.

    התקלה נפתחת כ"פתוחה" והמזגן מסומן "תקול". בלי התראה: התראות נשלחות רק על חשד אוטומטי.
    """
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית יכול להוסיף תקלה")
    with _http_errors(), connect() as conn:
        fault_id = create_fault(conn, kind="ac", source="caretaker", ac_id=body.ac_id,
                                description=body.description, user=user)["id"]
        return _with_history(conn, get_fault(conn, fault_id), user)


@router.post("/{fault_id}/actions")
def post_action(fault_id: int, body: ActionRequest, user=Depends(get_current_user)):
    """אב הבית משנה סטטוס: confirm (מאשר תקלה), false_alarm (התראת שווא), start_work (בטיפול)."""
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית יכול לשנות סטטוס של תקלה")
    with _http_errors(), connect() as conn:
        fault = apply_action(conn, fault_id, body.action, user=user, note=body.note)
        return _with_history(conn, fault, user)


@router.post("/{fault_id}/repairs")
def post_repair(fault_id: int, body: RepairRequest, user=Depends(get_current_user)):
    """אב הבית רושם תיקון, והתקלה עוברת ל"תוקן ובבדיקה" (אישיו #27)."""
    with _http_errors(), connect() as conn:
        fault = record_repair(conn, fault_id, user=user, work_done=body.work_done, cost=body.cost,
                              technician=body.technician, repair_date=body.date)
        return _with_history(conn, fault, user)


@router.post("/{fault_id}/technician-message")
def post_technician_message(fault_id: int, user=Depends(get_current_user)):
    """הודעה בעברית לטכנאי על תקלת מזגן פעילה (אישיו #102). אב הבית עורך ומעתיק, ושום דבר לא נשמר."""
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית יכול להכין הודעה לטכנאי")
    with _http_errors(), connect() as conn:
        return {"message": build_message(conn, fault_id)}
