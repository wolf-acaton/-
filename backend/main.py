import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api import (acs, alerts, assistant, auth, cleaning, commands, decisions, faults, live, reports, rooms, savings,
                 sensors, settings, timetable, users, weather)
from auth.tokens import SECRET_ENV as TOKEN_SECRET_ENV
from db.upgrade import upgrade
from device_keys import SECRET_ENV


@asynccontextmanager
async def lifespan(app):
    # בלי סוד הכניסה (#130) אי אפשר להתחבר בכלל, אז השרת מסרב לעלות - לא רק אזהרה
    if not os.environ.get(TOKEN_SECRET_ENV):
        raise SystemExit(
            f"{TOKEN_SECRET_ENV} is not set. בלי זה אי אפשר להתחבר למערכת, אז השרת לא עולה.\n"
            f"מגדירים לפני ההרצה, cmd:        set {TOKEN_SECRET_ENV}=<סוד ארוך>\n"
            f"                      PowerShell: $env:{TOKEN_SECRET_ENV}=\"<סוד ארוך>\"\n"
            "ראו README, סעיף סוד ההתחברות."
        )
    # מסד ישן אחרי git pull: מוסיפים מה שחסר (טבלאות, עמודות, כללים, הגדרות), בלי למחוק נתונים
    for change in upgrade():
        logging.getLogger("uvicorn.error").info("db.upgrade: %s", change)
    if not os.environ.get(SECRET_ENV):
        logging.getLogger("uvicorn.error").warning(
            "%s is not set: every sensor reading will be rejected (401). See README, section device keys.", SECRET_ENV)
    yield


app = FastAPI(title="Aklima API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(rooms.router)
app.include_router(decisions.router)
app.include_router(sensors.router)
app.include_router(commands.router)
app.include_router(acs.router)
app.include_router(cleaning.router)
app.include_router(alerts.router)
app.include_router(faults.router)
app.include_router(live.router)
app.include_router(settings.router)
app.include_router(savings.router)
app.include_router(reports.router)
app.include_router(users.router)
app.include_router(timetable.router)
app.include_router(weather.router)
app.include_router(assistant.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "system": "aklima"}
