"""מיזי – עוזר הצ'אט (אישיו #101). לאב הבית ולהנהלה בלבד; מזכירת שנתון מקבלת 403.

GET  /api/assistant/status   האם מיזי מחובר ל-AI (הנורה באנטנה: ירוקה או אפורה)
POST /api/assistant/ask      {"question": "...", "history": [{"role": "user"|"assistant", "text": "..."}]}
"""

from typing import List, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import assistant
from auth.current_user import get_current_user
from db.database import connect

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


class Message(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=4000)


class Question(BaseModel):
    question: str = Field(max_length=2000)
    history: List[Message] = Field(default_factory=list, max_length=20)


def _allowed(user):
    if user["role"] not in assistant.ROLES:
        raise HTTPException(status_code=403, detail="מיזי זמין לאב הבית ולהנהלה")
    return user


@router.get("/status")
def get_status(user=Depends(get_current_user)):
    _allowed(user)
    return assistant.status()


@router.post("/ask")
def ask(body: Question, user=Depends(get_current_user)):
    _allowed(user)
    history = [m.model_dump() for m in body.history]
    try:
        with connect() as conn:
            return assistant.answer(conn, body.question, history)
    except assistant.QuestionError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
