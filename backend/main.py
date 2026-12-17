from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from db.database import connect
from decision_log import DecisionError, get_decisions, get_work_hours

app = FastAPI(title="Aklima API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    return {"status": "ok", "system": "aklima"}


# ---------- יומן החלטות ושעות עבודה (אישיו #7) ----------

@app.get("/api/decisions")
def list_decisions(ac_id: str | None = None, room_id: str | None = None, source: str | None = None,
                   since: str | None = None, until: str | None = None, limit: int = 100):
    """היומן, מהחדש לישן. אפשר לסנן לפי מזגן, חדר, מקור וזמנים."""
    with connect() as conn:
        return get_decisions(conn, ac_id=ac_id, room_id=room_id, source=source,
                             since=since, until=until, limit=min(limit, 1000))


@app.get("/api/work-hours")
def all_work_hours():
    """שעות העבודה של כל המזגנים."""
    with connect() as conn:
        return get_work_hours(conn)


@app.get("/api/acs/{ac_id}/work-hours")
def ac_work_hours(ac_id: str):
    """שעות העבודה של מזגן אחד."""
    with connect() as conn:
        try:
            return get_work_hours(conn, ac_id=ac_id)[0]
        except DecisionError as e:
            raise HTTPException(status_code=404, detail=str(e)) from None
