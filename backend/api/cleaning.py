"""רשימת "לניקוי" ורישום ניקוי (אישיו #36, FR-24, BR-15). החישוב: backend/cleaning.py.

אב הבית וההנהלה רואים את כל המזגנים, מזכירה רק את המזגנים של השנתון שלה.
רק אב הבית לוחץ "נוקה" (סעיף 6.4 באפיון).
"""

from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.security import HTTPBearer
from pydantic import BaseModel

from auth.current_user import get_current_user
from auth.permissions import CARETAKER, SECRETARY
from cleaning import AcNotFound, CleaningError, cleaning_list, mark_cleaned
from db.database import connect

router = APIRouter(prefix="/api/cleaning", tags=["cleaning"], dependencies=[Depends(HTTPBearer(auto_error=False))])


class CleanedBody(BaseModel):
    date: Optional[str] = None  # YYYY-MM-DD. בלי תאריך: היום לפי השעון של המערכת


@router.get("")
def get_cleaning_list(user=Depends(get_current_user)):
    """המזגנים שהגיעו לסף, מהדחוף ביותר. can_mark: האם מותר ללחוץ "נוקה"."""
    grade_id = user["grade_id"] if user["role"] == SECRETARY else None
    if user["role"] == SECRETARY and grade_id is None:
        return {"can_mark": False, "every_work_hours": None, "is_active": False, "acs": []}
    with connect() as conn:
        result = cleaning_list(conn, grade_id=grade_id)
    return {"can_mark": user["role"] == CARETAKER, **result}


@router.post("/{tag}")
def ac_cleaned(tag: str, body: Optional[CleanedBody] = Body(default=None), user=Depends(get_current_user)):
    """"נוקה": המונה מתאפס והניקוי נשמר בהיסטוריה של המזגן. לפי התג שעל המדבקה (AC-101-1)."""
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית יכול לרשום ניקוי")
    try:
        with connect() as conn:
            ac = conn.execute("SELECT id FROM acs WHERE tag = ?", (tag.strip().upper(),)).fetchone()
            if ac is None:
                raise AcNotFound("המזגן לא נמצא")
            return mark_cleaned(conn, ac["id"], user_id=user["id"], day=body.date if body else None)
    except AcNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except CleaningError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
