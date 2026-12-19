"""דוח התחזוקה (אישיו #48). אב הבית וההנהלה רואים, לקריאה בלבד. מזכירה לא."""

from fastapi import APIRouter, Depends, HTTPException

from auth.current_user import get_current_user
from auth.permissions import CARETAKER, MANAGEMENT
from db.database import connect
from maintenance_report import maintenance_report

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("/maintenance")
def get_maintenance_report(user=Depends(get_current_user)):
    if user["role"] not in (CARETAKER, MANAGEMENT):
        raise HTTPException(status_code=403, detail="הדוח מוצג לאב הבית ולהנהלה")
    with connect() as conn:
        return maintenance_report(conn)
