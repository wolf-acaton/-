from fastapi import Header, HTTPException

from auth.tokens import read_token
from db.database import connect


def user_from_token(token):
    """The active user that this token belongs to, or None. Used also by the WebSocket (#12)."""
    user_id = read_token(token) if token else None
    if user_id is None:
        return None
    with connect() as conn:
        user = conn.execute(
            "SELECT id, name, username, role, grade_id, is_active FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if user is None or not user["is_active"]:
        return None
    return dict(user)


def get_current_user(authorization: str = Header(default="")):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="צריך להתחבר")
    user_id = read_token(token)
    if user_id is None:
        raise HTTPException(status_code=401, detail="ההתחברות לא בתוקף, צריך להתחבר שוב")
    user = user_from_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="המשתמשת לא פעילה")
    return user
