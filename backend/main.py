import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api import (acs, alerts, assistant, auth, cleaning, commands, decisions, faults, live, reports, rooms, savings,
                 sensors, settings, timetable, users, weather)
from db.upgrade import upgrade


@asynccontextmanager
async def lifespan(app):
    # מסד ישן אחרי git pull: מוסיפים מה שחסר (טבלאות, עמודות, כללים, הגדרות), בלי למחוק נתונים
    for change in upgrade():
        logging.getLogger("uvicorn.error").info("db.upgrade: %s", change)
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
