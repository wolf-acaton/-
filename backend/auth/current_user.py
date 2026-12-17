from fastapi import Header, HTTPException

from auth.tokens import read_token
from db.database import connect


def get_current_user(authorization: str = Header(default="")):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="צריך להתחבר")
    user_id = read_token(token)
    if user_id is None:
        raise HTTPException(status_code=401, detail="ההתחברות לא בתוקף, צריך להתחבר שוב")
    with connect() as conn:
        user = conn.execute(
            "SELECT id, name, username, role, grade_id, is_active FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if user is None or not user["is_active"]:
        raise HTTPException(status_code=401, detail="המשתמשת לא פעילה")
    return dict(user)
