
import os
from typing import Optional
from datetime import timedelta
from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, EmailStr
from .common import *

os.environ.setdefault("SERVICE_NAME", "doctor-service")
app = FastAPI(title="Doctor and Scheduling Service", version="1.0.0")
app.middleware("http")(add_correlation_and_logging)
conn = db()
CLINIC_START_HOUR = int(os.getenv("CLINIC_START_HOUR", "9"))
CLINIC_END_HOUR = int(os.getenv("CLINIC_END_HOUR", "18"))
SLOT_MINUTES = int(os.getenv("SLOT_MINUTES", "30"))
MAX_APPTS_PER_DAY = int(os.getenv("MAX_APPTS_PER_DAY", "16"))

class DoctorIn(BaseModel):
    name: str
    email: EmailStr
    phone: str
    department: str
    specialization: str
    active: bool = True

@app.on_event("startup")
def startup():
    conn.execute('''CREATE TABLE IF NOT EXISTS doctors(
        doctor_id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL,
        phone TEXT NOT NULL,
        department TEXT NOT NULL,
        specialization TEXT NOT NULL,
        active INTEGER DEFAULT 1,
        created_at TEXT NOT NULL,
        version INTEGER DEFAULT 1
    )''')
    load_csv_once(conn, "doctors", "data/hms_doctors_indian(1).csv", ["doctor_id","name","email","phone","department","specialization","created_at"])
    conn.execute("UPDATE doctors SET active=1 WHERE active IS NULL")
    conn.commit()

@app.get("/health")
def health(): return {"status":"UP", "service":"doctor-service"}
@app.get("/metrics")
def metrics(): return metrics_response()

@app.get("/v1/doctors")
def list_doctors(department: Optional[str]=None, limit: int=20, offset: int=0):
    limit, offset = paginate(limit, offset)
    params=[]; where="WHERE active=1"
    if department:
        where += " AND LOWER(department)=?"; params.append(department.lower())
    rows = conn.execute(f"SELECT * FROM doctors {where} ORDER BY doctor_id LIMIT ? OFFSET ?", params+[limit,offset]).fetchall()
    return {"items": rows_to_dicts(rows), "limit": limit, "offset": offset}

@app.get("/v1/doctors/{doctor_id}")
def get_doctor(doctor_id: int):
    row = conn.execute("SELECT * FROM doctors WHERE doctor_id=?", (doctor_id,)).fetchone()
    if not row: raise HTTPException(404, "Doctor not found")
    return row_to_dict(row)

@app.get("/v1/doctors/{doctor_id}/availability")
def validate_availability(doctor_id: int, department: str, slot_start: str, slot_end: str):
    doctor = get_doctor(doctor_id)
    start, end = parse_dt(slot_start), parse_dt(slot_end)
    reasons = []
    if not doctor["active"]: reasons.append("Doctor inactive")
    if doctor["department"].lower() != department.lower(): reasons.append("Department mismatch")
    if start.minute not in (0, 30) or (end-start) != timedelta(minutes=SLOT_MINUTES): reasons.append("Slot must be fixed 30-minute interval")
    if start.hour < CLINIC_START_HOUR or end.hour > CLINIC_END_HOUR or start.date()!=end.date(): reasons.append("Outside clinic hours")
    if start <= datetime.now(timezone.utc) + timedelta(hours=2): reasons.append("Minimum lead time is 2 hours")
    return {"available": len(reasons)==0, "doctor": doctor, "reasons": reasons}

@app.post("/v1/doctors", status_code=201)
def create_doctor(payload: DoctorIn, x_role: Optional[str]=Header(None)):
    require_role(x_role, {"admin"})
    cur = conn.execute("INSERT INTO doctors(name,email,phone,department,specialization,active,created_at,version) VALUES(?,?,?,?,?,?,?,1)",
                       (payload.name, payload.email, payload.phone, payload.department, payload.specialization, int(payload.active), now_utc()))
    conn.commit()
    return get_doctor(cur.lastrowid)
