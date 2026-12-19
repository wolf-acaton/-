"""פקודה מהלוח למזגן (אישיו #24, FR-02). בשביל הכפתורים במסך החדר.

מותר לאב הבית בכל חדר, ולמזכירה רק בחדרים של השנתון שלה. ההנהלה צופה בלבד.
הדלקה וכיבוי מהלוח גוברים על הכללים עד valid_until (BR-11, אישיו #40, board_command.py).
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.current_user import get_current_user
from auth.permissions import can_control_room
from board_command import active_board_command
from commands import CommandError, send_command
from db.database import connect

router = APIRouter(prefix="/api", tags=["commands"])


class CommandRequest(BaseModel):
    action: str  # on / off / relay_on / relay_off


@router.post("/acs/{ac_id}/command")
def command_ac(ac_id: str, data: CommandRequest, user=Depends(get_current_user)):
    with connect() as conn:
        room = conn.execute(
            "SELECT r.* FROM acs a JOIN rooms r ON r.id = a.room_id WHERE a.id = ?", (ac_id,)
        ).fetchone()
        if room is None:
            raise HTTPException(status_code=404, detail="המזגן לא נמצא")
        if not can_control_room(user, room):
            raise HTTPException(status_code=403, detail="אין הרשאה לשלוט בחדר הזה")
        try:
            result = send_command(conn, ac_id, data.action, f"פקודה ידנית מהלוח – {user['name']}",
                                  source="dashboard", user_id=user["id"])
        except CommandError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        board = active_board_command(conn, ac_id)
        return {**result, "valid_until": board["until"] if board else None}
