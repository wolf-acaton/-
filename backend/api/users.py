import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.current_user import get_current_user
from auth.permissions import CARETAKER, MANAGEMENT, SECRETARY
from db.database import connect
from db.passwords import hash_password

router = APIRouter(prefix="/api/users", tags=["users"])

ROLES = (CARETAKER, SECRETARY, MANAGEMENT)
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.]{3,30}$")
MIN_PASSWORD = 4
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_EMAIL = 120


class NewUser(BaseModel):
    name: str
    username: str
    password: str
    role: str
    grade_id: Optional[int] = None
    email: Optional[str] = None


class UserChanges(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    grade_id: Optional[int] = None
    is_active: Optional[bool] = None
    password: Optional[str] = None
    email: Optional[str] = None


def require_caretaker(user=Depends(get_current_user)):
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית מנהל משתמשות")
    return user


def user_out(row):
    return {
        "id": row["id"],
        "name": row["name"],
        "username": row["username"],
        "role": row["role"],
        "grade_id": row["grade_id"],
        "grade_name": row["grade_name"],
        "email": row["email"],
        "is_active": bool(row["is_active"]),
    }


def _load(conn, user_id):
    return conn.execute(
        "SELECT u.*, g.name AS grade_name FROM users u LEFT JOIN grades g ON g.id = u.grade_id "
        "WHERE u.id = ?", (user_id,)
    ).fetchone()


def _check_name(name):
    name = (name or "").strip()
    if not name or len(name) > 60:
        raise HTTPException(status_code=400, detail="צריך שם (עד 60 תווים)")
    return name


def _check_email(email):
    """כתובת למייל על התראה דחופה (#121). ריק = בלי מייל (None)."""
    email = (email or "").strip()
    if not email:
        return None
    if len(email) > MAX_EMAIL or not EMAIL_PATTERN.match(email):
        raise HTTPException(status_code=400, detail="כתובת המייל לא תקינה")
    return email


def _check_password(password):
    if password is None or len(password) < MIN_PASSWORD:
        raise HTTPException(status_code=400, detail=f"הסיסמה צריכה להיות לפחות {MIN_PASSWORD} תווים")
    return password


def _check_role_and_grade(conn, role, grade_id):
    if role not in ROLES:
        raise HTTPException(status_code=400, detail="תפקיד לא מוכר")
    if role == SECRETARY:
        if grade_id is None:
            raise HTTPException(status_code=400, detail="למזכירה צריך לבחור שנתון")
        if conn.execute("SELECT 1 FROM grades WHERE id = ?", (grade_id,)).fetchone() is None:
            raise HTTPException(status_code=400, detail="השנתון לא קיים")
        return grade_id
    return None


@router.get("")
def list_users(user=Depends(require_caretaker)):
    with connect() as conn:
        rows = conn.execute(
            "SELECT u.*, g.name AS grade_name FROM users u LEFT JOIN grades g ON g.id = u.grade_id "
            "ORDER BY u.is_active DESC, u.role, u.name"
        ).fetchall()
        grades = conn.execute("SELECT id, name FROM grades ORDER BY floor").fetchall()
    return {"users": [user_out(r) for r in rows], "grades": [dict(g) for g in grades]}


@router.post("", status_code=201)
def create_user(data: NewUser, user=Depends(require_caretaker)):
    name = _check_name(data.name)
    username = data.username.strip()
    if not USERNAME_PATTERN.match(username):
        raise HTTPException(status_code=400,
                            detail="שם המשתמשת: 3 עד 30 תווים, אותיות באנגלית, ספרות, נקודה או קו תחתון")
    password = _check_password(data.password)
    email = _check_email(data.email)
    with connect() as conn:
        grade_id = _check_role_and_grade(conn, data.role, data.grade_id)
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            raise HTTPException(status_code=409, detail="שם המשתמשת הזה כבר תפוס")
        cur = conn.execute(
            "INSERT INTO users (name, username, password_hash, role, grade_id, email, is_active) "
            "VALUES (?, ?, ?, ?, ?, ?, 1)",
            (name, username, hash_password(password), data.role, grade_id, email),
        )
        return user_out(_load(conn, cur.lastrowid))


@router.put("/{user_id}")
def update_user(user_id: int, data: UserChanges, user=Depends(require_caretaker)):
    changes = data.model_dump(exclude_unset=True)
    with connect() as conn:
        row = _load(conn, user_id)
        if row is None:
            raise HTTPException(status_code=404, detail="המשתמשת לא נמצאה")
        if user_id == user["id"]:
            if changes.get("is_active") is False:
                raise HTTPException(status_code=400, detail="אי אפשר להשבית את עצמך")
            if "role" in changes and changes["role"] != CARETAKER:
                raise HTTPException(status_code=400, detail="אי אפשר להוריד לעצמך את התפקיד של אב הבית")

        name = _check_name(changes["name"]) if "name" in changes else row["name"]
        role = changes.get("role", row["role"]) or row["role"]
        grade_id = changes["grade_id"] if "grade_id" in changes else row["grade_id"]
        grade_id = _check_role_and_grade(conn, role, grade_id)
        is_active = changes["is_active"] if changes.get("is_active") is not None else bool(row["is_active"])
        email = _check_email(changes["email"]) if "email" in changes else row["email"]

        conn.execute(
            "UPDATE users SET name = ?, role = ?, grade_id = ?, is_active = ?, email = ? WHERE id = ?",
            (name, role, grade_id, 1 if is_active else 0, email, user_id),
        )
        if changes.get("password") is not None:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                         (hash_password(_check_password(changes["password"])), user_id))
        return user_out(_load(conn, user_id))
