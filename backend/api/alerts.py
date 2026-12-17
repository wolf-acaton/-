from fastapi import APIRouter, Depends, HTTPException

from alerts import alerts_for_user, mark_read, unread_count
from auth.current_user import get_current_user
from db.database import connect

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


def alert_out(row):
    return {
        "id": row["id"],
        "timestamp": row["timestamp"],
        "type": row["type"],
        "room_id": row["room_id"],
        "ac_id": row["ac_id"],
        "message": row["message"],
        "outcome": row["outcome"],
        "is_read": bool(row["is_read"]),
        "is_evening": bool(row["is_evening"]),
    }


@router.get("")
def list_alerts(unread: bool = False, limit: int = 100, user=Depends(get_current_user)):
    limit = max(1, min(limit, 500))
    with connect() as conn:
        rows = alerts_for_user(conn, user["id"], unread_only=unread, limit=limit)
    return [alert_out(r) for r in rows]


@router.get("/unread-count")
def get_unread_count(user=Depends(get_current_user)):
    with connect() as conn:
        return {"unread": unread_count(conn, user["id"])}


@router.post("/{alert_id}/read")
def read_alert(alert_id: int, user=Depends(get_current_user)):
    with connect() as conn:
        if not mark_read(conn, alert_id, user["id"]):
            raise HTTPException(status_code=404, detail="ההתראה לא נמצאה")
    return {"ok": True}
