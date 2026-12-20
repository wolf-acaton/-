from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.current_user import get_current_user
from auth.tokens import create_token
from db.database import connect
from db.passwords import hash_password, verify_password

router = APIRouter(prefix="/api", tags=["auth"])

MIN_PASSWORD = 4


class LoginRequest(BaseModel):
    username: str
    password: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


def public_user(user):
    return {
        "id": user["id"],
        "name": user["name"],
        "username": user["username"],
        "role": user["role"],
        "grade_id": user["grade_id"],
    }


@router.post("/login")
def login(data: LoginRequest):
    with connect() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ? AND is_active = 1",
            (data.username,),
        ).fetchone()
    if user is None or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="שם משתמש או סיסמה שגויים")
    return {"token": create_token(user["id"]), "user": public_user(user)}


@router.get("/me")
def me(user=Depends(get_current_user)):
    return public_user(user)


@router.put("/me/password")
def change_my_password(data: PasswordChange, user=Depends(get_current_user)):
    """החלפת סיסמה אישית, זמינה לכל משתמשת בכל זמן (אישיו #126). לא חובה - אופציה בלבד."""
    if len(data.new_password) < MIN_PASSWORD:
        raise HTTPException(status_code=400, detail=f"הסיסמה החדשה צריכה להיות לפחות {MIN_PASSWORD} תווים")
    with connect() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
        if row is None or not verify_password(data.current_password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="הסיסמה הנוכחית שגויה")
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(data.new_password), user["id"]),
        )
    return {"ok": True}
