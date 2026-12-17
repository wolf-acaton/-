"""דוח החיסכון (אישיו #31, FR-16). אב הבית וההנהלה רואים, מזכירה לא (סעיף 6.4 באפיון)."""

from fastapi import APIRouter, Depends, HTTPException

from auth.current_user import get_current_user
from auth.permissions import CARETAKER, MANAGEMENT
from db.database import connect
from savings import savings_report

router = APIRouter(prefix="/api/savings", tags=["savings"])


@router.get("")
def get_savings(user=Depends(get_current_user)):
    if user["role"] not in (CARETAKER, MANAGEMENT):
        raise HTTPException(status_code=403, detail="רק אב הבית וההנהלה יכולים לראות את דוח החיסכון")
    with connect() as conn:
        return savings_report(conn)
