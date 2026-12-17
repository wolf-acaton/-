"""רשימת תקלות וסטטוסים (אישיו #19): כתובות לממשק.

ההרשאות נבדקות כאן בשרת (סעיף 6.4 באפיון, FR-23, FR-27):
- אב הבית: רואה את כל התקלות, ורק הוא משנה סטטוס.
- מזכירה: רואה רק תקלות בחדרי השנתון שלה, לקריאה בלבד.
- הנהלה: רואה את כל התקלות, לקריאה בלבד.
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from auth.current_user import get_current_user
from auth.permissions import CARETAKER, MANAGEMENT, SECRETARY
from db.database import connect
from faults import (
    MAX_NOTE,
    USER_ACTIONS,
    FaultError,
    FaultNotFound,
    FaultPermissionError,
    FaultTransitionError,
    allowed_actions,
    apply_action,
    get_fault,
    get_history,
    list_faults,
)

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
    actions = allowed_actions(fault, user) if user["role"] == CARETAKER else []
    return {**fault, "actions": actions, "can_edit": user["role"] == CARETAKER}


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ActionName
    note: str | None = Field(default=None, max_length=MAX_NOTE)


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
        history = get_history(conn, fault_id)
    return {**_with_actions(fault, user), "history": history}


@router.post("/{fault_id}/actions")
def post_action(fault_id: int, body: ActionRequest, user=Depends(get_current_user)):
    """אב הבית משנה סטטוס: confirm (מאשר תקלה), false_alarm (התראת שווא), start_work (בטיפול)."""
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית יכול לשנות סטטוס של תקלה")
    try:
        with connect() as conn:
            fault = apply_action(conn, fault_id, body.action, user=user, note=body.note)
            history = get_history(conn, fault_id)
    except FaultNotFound:
        raise HTTPException(status_code=404, detail="התקלה לא נמצאה") from None
    except FaultPermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except FaultTransitionError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except FaultError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {**_with_actions(fault, user), "history": history}
