from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import Optional
from datetime import datetime
from pydantic import BaseModel
from ..database import get_db
from ..models import User, Talent, TalentAssignment, Task, Ticket, InternalStaff, Client
from ..utils import hash_password
from .deps import _auth, _td

router = APIRouter(prefix="/talent", tags=["talent"])


class TalentIn(BaseModel):
    full_name: str; email: str; phone: Optional[str] = None; location_region: Optional[str] = None
    location_country: Optional[str] = None; location_city: Optional[str] = None; timezone: Optional[str] = None
    status: Optional[str] = "active"; role: Optional[str] = None; department: Optional[str] = None
    hourly_rate: Optional[float] = 0; currency: Optional[str] = "USD"; skills: Optional[list] = []
    bio: Optional[str] = None; languages: Optional[list] = []; weekly_capacity_hours: Optional[float] = 40
    notes: Optional[str] = None; portal_enabled: Optional[bool] = False; portal_password: Optional[str] = None
    internet_mbps: Optional[float] = None; login_id: Optional[str] = None


@router.get("")
def list_talent(status: Optional[str] = None, db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(Talent)
    if status: q = q.filter(Talent.status == status)
    return [_td(t) for t in q.order_by(Talent.overall_score.desc())]


@router.post("", status_code=201)
def create_talent(d: TalentIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = Talent(**d.model_dump(exclude={"portal_password", "portal_enabled", "login_id"}))
    t.portal_password_hash = hash_password(d.portal_password or "Talent2026!")
    t.portal_enabled = d.portal_enabled if d.portal_enabled is not None else True
    t.avatar_initials = "".join(w[0] for w in d.full_name.split()[:2]).upper()
    # Auto-generate login_id if not provided
    if d.login_id:
        t.login_id = d.login_id.strip().lower()
    else:
        base = d.full_name.lower().replace(" ", "-")[:20]
        existing = db.query(Talent).filter(Talent.login_id == base).first()
        t.login_id = f"{base}-{db.query(Talent).count() + 1}" if existing else base
    db.add(t); db.commit(); db.refresh(t)
    return _td(t)


@router.get("/{i}")
def get_talent(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Talent).filter(Talent.id == i).first()
    if not t: raise HTTPException(404)
    d = _td(t)
    d["assignments"] = [{"client_id": a.client_id, "role": a.role_on_account, "hours": a.hours_per_week}
                        for a in db.query(TalentAssignment).filter(TalentAssignment.talent_id == i, TalentAssignment.is_active == True)]
    d["recent_tasks"] = [{"id": tk.id, "title": tk.title, "status": tk.status, "priority": tk.priority}
                         for tk in db.query(Task).filter(Task.talent_id == i).order_by(Task.created_at.desc()).limit(10)]
    return d


@router.put("/{i}")
def update_talent(i: int, d: TalentIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Talent).filter(Talent.id == i).first()
    if not t: raise HTTPException(404)
    for k, v in d.model_dump(exclude_unset=True).items():
        if k == "portal_password" and v:
            t.portal_password_hash = hash_password(v)
        elif k != "portal_password":
            setattr(t, k, v)
    db.commit(); db.refresh(t)
    return _td(t)


@router.delete("/{i}", status_code=204)
def del_talent(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Talent).filter(Talent.id == i).first()
    if not t: raise HTTPException(404)
    db.delete(t); db.commit()


@router.get("/{tid}/performance")
def talent_performance(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Talent).filter(Talent.id == tid).first()
    if not t: raise HTTPException(404)
    tasks = db.query(Task).filter(Task.talent_id == tid).all()
    total = len(tasks); done = len([x for x in tasks if x.status == "completed"])
    in_prog = len([x for x in tasks if x.status == "in_progress"])
    overdue = len([x for x in tasks if x.due_date and x.due_date < datetime.utcnow() and x.status != "completed"])
    tickets = db.query(Ticket).filter(Ticket.talent_id == tid).all()
    ticket_count = len(tickets); resolved = len([x for x in tickets if x.status == "resolved"])
    assignments = db.query(TalentAssignment).filter(TalentAssignment.talent_id == tid, TalentAssignment.is_active == True).all()
    client_names = []
    for a in assignments:
        c = db.query(Client).filter(Client.id == a.client_id).first()
        if c: client_names.append(c.name)
    return {
        "talent": _td(t),
        "tasks": {"total": total, "completed": done, "in_progress": in_prog, "overdue": overdue, "completion_rate": round(done / max(total, 1) * 100, 1)},
        "tickets": {"total": ticket_count, "resolved": resolved},
        "clients": client_names, "assignment_count": len(assignments),
        "scores": {"overall": t.overall_score, "quality": t.quality_score, "productivity": t.productivity_score,
                    "reliability": t.reliability_score, "communication": t.communication_score},
    }


@router.post("/{tid}/promote")
def promote_talent(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Talent).filter(Talent.id == tid).first()
    if not t: raise HTTPException(404)
    existing = db.query(InternalStaff).filter(InternalStaff.email == t.email).first()
    if existing: return {"ok": True, "message": f"{t.full_name} is already on staff"}
    s = InternalStaff(full_name=t.full_name, email=t.email, role=t.role, department=t.department,
                      portal_password_hash=t.portal_password_hash, portal_enabled=True, start_date=datetime.utcnow())
    db.add(s); db.commit()
    return {"ok": True, "message": f"{t.full_name} promoted to internal staff"}


@router.post("/{tid}/reset-password")
async def reset_talent_password(tid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Reset a talent's portal password. Returns the new plain-text password ONCE."""
    from ..utils import log_activity
    import secrets, string
    t = db.query(Talent).filter(Talent.id == tid).first()
    if not t: raise HTTPException(404)
    body = {}
    try: body = await req.json()
    except: pass
    new_pw = body.get("password", "").strip()
    if not new_pw:
        # Generate a strong random password
        alphabet = string.ascii_letters + string.digits
        new_pw = ''.join(secrets.choice(alphabet) for _ in range(12))
    t.portal_password_hash = hash_password(new_pw)
    db.commit()
    log_activity(db, "admin", u.full_name, "reset_password", "talent", t.id,
                 f"Password reset for {t.full_name}")
    return {"ok": True, "login_id": t.login_id, "password": new_pw,
            "message": "Save this password now — it will not be shown again."}
