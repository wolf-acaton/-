from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api import (acs, alerts, auth, cleaning, commands, decisions, faults, live, rooms, savings, sensors,
                 settings, timetable, users, weather)

app = FastAPI(title="Aklima API")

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
app.include_router(users.router)
app.include_router(timetable.router)
app.include_router(weather.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "system": "aklima"}
