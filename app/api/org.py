from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import Optional
from pydantic import BaseModel
from ..database import get_db
from ..models import User, Client, Talent, Task, Ticket, Department, Team, TeamMember, InternalStaff, TalentAssignment
from ..utils import hash_password
from .deps import _auth, _td
from datetime import datetime

router = APIRouter(tags=["org"])


# ─── Staff (internal) ───
class StaffIn(BaseModel):
    full_name: str; email: str; role: Optional[str] = None; department: Optional[str] = None
    phone: Optional[str] = None; salary: Optional[float] = 0; notes: Optional[str] = None
    portal_password: Optional[str] = None; portal_enabled: Optional[bool] = True
    location_region: Optional[str] = None; location_country: Optional[str] = None; location_city: Optional[str] = None


@router.get("/staff")
def list_staff(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": s.id, "login_id": s.login_id, "full_name": s.full_name, "email": s.email, "role": s.role,
             "department": s.department, "phone": s.phone, "salary": s.salary, "status": s.status,
             "portal_enabled": s.portal_enabled, "notes": s.notes, "presence": s.presence or "offline",
             "location_region": s.location_region, "location_country": s.location_country,
             "location_city": s.location_city,
             "start_date": s.start_date.isoformat() if s.start_date else None,
             "created_at": s.created_at.isoformat() if s.created_at else None}
            for s in db.query(InternalStaff).order_by(InternalStaff.full_name)]


@router.post("/staff", status_code=201)
def create_staff(d: StaffIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    s = InternalStaff(full_name=d.full_name, email=d.email, role=d.role, department=d.department,
                      phone=d.phone, salary=d.salary, notes=d.notes, start_date=datetime.utcnow(),
                      location_region=d.location_region, location_country=d.location_country,
                      location_city=d.location_city,
                      portal_password_hash=hash_password(d.portal_password or "Staff2026!"),
                      portal_enabled=d.portal_enabled if d.portal_enabled is not None else True)
    # Auto-generate login_id
    base = d.full_name.lower().replace(" ", "-")[:20]
    existing = db.query(InternalStaff).filter(InternalStaff.login_id == base).first()
    s.login_id = f"{base}-{db.query(InternalStaff).count() + 1}" if existing else base
    db.add(s); db.commit(); db.refresh(s)
    return {"id": s.id, "full_name": s.full_name}


@router.put("/staff/{i}")
async def update_staff(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from datetime import datetime
    s = db.query(InternalStaff).filter(InternalStaff.id == i).first()
    if not s: raise HTTPException(404)
    body = await req.json()
    # Fields the client should never set directly
    SKIP = {'id', 'created_at', 'portal_password_hash', 'last_seen_at', 'presence'}
    DATE_FIELDS = {'start_date'}
    for k, v in body.items():
        if k in SKIP:
            continue
        if k == "portal_password" and v:
            s.portal_password_hash = hash_password(v)
            continue
        if not hasattr(s, k):
            continue
        # Parse date strings to datetime objects
        if k in DATE_FIELDS and isinstance(v, str):
            if v.strip() == "":
                v = None
            else:
                try:
                    # Handle ISO format and date-only format
                    v = datetime.fromisoformat(v.replace('Z', '+00:00'))
                except (ValueError, TypeError):
                    try:
                        v = datetime.strptime(v[:10], '%Y-%m-%d')
                    except (ValueError, TypeError):
                        continue
        setattr(s, k, v)
    db.commit()
    return {"ok": True}


@router.delete("/staff/{i}", status_code=204)
def del_staff(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    s = db.query(InternalStaff).filter(InternalStaff.id == i).first()
    if not s: raise HTTPException(404)
    db.delete(s); db.commit()


@router.post("/staff/{i}/reset-password")
async def reset_staff_password(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Reset staff portal password. Returns the new plain-text password ONCE."""
    from ..utils import log_activity
    import secrets, string
    s = db.query(InternalStaff).filter(InternalStaff.id == i).first()
    if not s: raise HTTPException(404)
    body = {}
    try: body = await req.json()
    except: pass
    new_pw = body.get("password", "").strip()
    if not new_pw:
        alphabet = string.ascii_letters + string.digits
        new_pw = ''.join(secrets.choice(alphabet) for _ in range(12))
    s.portal_password_hash = hash_password(new_pw)
    db.commit()
    log_activity(db, "admin", u.full_name, "reset_password", "staff", s.id,
                 f"Password reset for {s.full_name}")
    return {"ok": True, "login_id": s.login_id, "password": new_pw,
            "message": "Save this password now — it will not be shown again."}


# ─── Departments ───
class DeptIn(BaseModel):
    name: str; description: Optional[str] = None; color: Optional[str] = "#22d3ee"
    icon: Optional[str] = "⚙️"; head_talent_id: Optional[int] = None


@router.get("/departments")
def list_depts(db: Session = Depends(get_db), u: User = Depends(_auth)):
    depts = db.query(Department).order_by(Department.name).all()
    result = []
    for d in depts:
        members = db.query(Talent).filter(Talent.department == d.name, Talent.status == "active").all()
        head = db.query(Talent).filter(Talent.id == d.head_talent_id).first() if d.head_talent_id else None
        result.append({
            "id": d.id, "name": d.name, "description": d.description, "color": d.color, "icon": d.icon,
            "head": {"id": head.id, "name": head.full_name} if head else None,
            "member_count": len(members),
            "avg_score": round(sum(m.overall_score or 0 for m in members) / max(len(members), 1), 1),
            "members": [{"id": m.id, "name": m.full_name, "role": m.role, "score": m.overall_score,
                          "avatar": m.avatar_initials or m.full_name[0]} for m in members],
        })
    return result


@router.post("/departments", status_code=201)
def create_dept(d: DeptIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    dept = Department(**d.model_dump()); db.add(dept); db.commit(); db.refresh(dept)
    return {"id": dept.id, "name": dept.name}


@router.delete("/departments/{did}", status_code=204)
def del_dept(did: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    d = db.query(Department).filter(Department.id == did).first()
    if not d: raise HTTPException(404)
    db.delete(d); db.commit()


# ─── Teams ───
class TeamIn(BaseModel):
    name: str; client_id: Optional[int] = None; department_id: Optional[int] = None; description: Optional[str] = None

class TeamMemberIn(BaseModel):
    talent_id: int; role_in_team: Optional[str] = "Member"

class TeamGroupIn(BaseModel):
    client_id: int; talent_ids: list; group_name: Optional[str] = "Default Team"


@router.get("/teams")
def list_teams(status: Optional[str] = None, db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(Team)
    if status and status != "all":
        q = q.filter(Team.status == status)
    teams = q.order_by(Team.created_at.desc()).all()
    result = []
    for t in teams:
        members = db.query(TeamMember).filter(TeamMember.team_id == t.id).all()
        client = db.query(Client).filter(Client.id == t.client_id).first() if t.client_id else None
        dept = db.query(Department).filter(Department.id == t.department_id).first() if t.department_id else None
        member_data = []
        for m in members:
            tal = db.query(Talent).filter(Talent.id == m.talent_id).first()
            if tal:
                member_data.append({"id": m.id, "talent_id": tal.id, "name": tal.full_name, "role": tal.role,
                                    "role_in_team": m.role_in_team, "is_lead": m.is_lead or False,
                                    "score": tal.overall_score, "avatar": tal.avatar_initials or tal.full_name[0]})
        result.append({
            "id": t.id, "name": t.name, "description": t.description,
            "color": t.color or "#3b9eff", "icon": t.icon or "👥",
            "status": t.status or "active", "tags": t.tags or [],
            "slack_channel": t.slack_channel,
            "meeting_cadence": t.meeting_cadence or "none",
            "meeting_day": t.meeting_day, "meeting_time": t.meeting_time,
            "goals": t.goals, "kpis": t.kpis or [],
            "sop_ids": t.sop_ids or [],
            "capacity_hours": t.capacity_hours or 0,
            "hourly_rate": t.hourly_rate or 0,
            "notes": t.notes,
            "archived_at": t.archived_at.isoformat() if t.archived_at else None,
            "client": {"id": client.id, "name": client.name} if client else None,
            "department": {"id": dept.id, "name": dept.name} if dept else None,
            "members": member_data, "member_count": len(member_data),
        })
    return result


@router.post("/teams", status_code=201)
def create_team(d: TeamIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = Team(**d.model_dump()); db.add(t); db.commit(); db.refresh(t)
    return {"id": t.id, "name": t.name}


@router.put("/teams/{tid}")
async def update_team(tid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Edit any team field including name, colour, icon, status, tags, cadence, KPIs, capacity, rate, notes"""
    t = db.query(Team).filter(Team.id == tid).first()
    if not t: raise HTTPException(404)
    body = await req.json()
    allowed = {"name", "description", "client_id", "department_id", "color", "icon",
               "status", "tags", "slack_channel", "meeting_cadence", "meeting_day",
               "meeting_time", "goals", "kpis", "sop_ids", "capacity_hours",
               "hourly_rate", "notes"}
    for k, v in body.items():
        if k in allowed:
            setattr(t, k, v)
    db.commit()
    return {"ok": True}


@router.post("/teams/{tid}/archive")
def archive_team(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Team).filter(Team.id == tid).first()
    if not t: raise HTTPException(404)
    from datetime import datetime
    t.status = "archived"
    t.archived_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


@router.post("/teams/{tid}/unarchive")
def unarchive_team(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Team).filter(Team.id == tid).first()
    if not t: raise HTTPException(404)
    t.status = "active"
    t.archived_at = None
    db.commit()
    return {"ok": True}


@router.get("/teams/{tid}/stats")
def team_stats(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Aggregated stats for a team: members, hours, avg score, completed tasks, billable"""
    from ..models import TalentAssignment, Task
    from datetime import datetime, timedelta
    t = db.query(Team).filter(Team.id == tid).first()
    if not t: raise HTTPException(404)
    members = db.query(TeamMember).filter(TeamMember.team_id == tid).all()
    talent_ids = [m.talent_id for m in members]
    total_hours = 0
    avg_score = 0
    if talent_ids:
        assignments = db.query(TalentAssignment).filter(
            TalentAssignment.talent_id.in_(talent_ids),
            TalentAssignment.is_active == True,
        ).all()
        total_hours = sum(a.hours_per_week or 0 for a in assignments)
        talents = db.query(Talent).filter(Talent.id.in_(talent_ids)).all()
        scores = [x.overall_score for x in talents if x.overall_score]
        avg_score = round(sum(scores) / len(scores), 1) if scores else 0
    # Tasks this month
    month_start = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    tasks_q = db.query(Task).filter(Task.created_at >= month_start)
    if talent_ids:
        tasks_q = tasks_q.filter(Task.talent_id.in_(talent_ids))
    tasks_this_month = tasks_q.count()
    completed_this_month = tasks_q.filter(Task.status == "completed").count()
    capacity = t.capacity_hours or 0
    utilization = round((total_hours / capacity * 100), 0) if capacity else 0
    rate = t.hourly_rate or 0
    monthly_billable = round(capacity * rate * 4.33, 0) if capacity and rate else 0
    return {
        "member_count": len(members),
        "total_weekly_hours": total_hours,
        "capacity_hours": capacity,
        "utilization_pct": utilization,
        "avg_score": avg_score,
        "tasks_this_month": tasks_this_month,
        "completed_this_month": completed_this_month,
        "completion_rate": round((completed_this_month / tasks_this_month * 100), 0) if tasks_this_month else 0,
        "sop_count": len(t.sop_ids or []),
        "hourly_rate": rate,
        "monthly_billable": monthly_billable,
    }


@router.put("/teams/{tid}/members/{mid}")
async def update_team_member(tid: int, mid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Change a member's role_in_team"""
    m = db.query(TeamMember).filter(TeamMember.team_id == tid, TeamMember.id == mid).first()
    if not m: raise HTTPException(404)
    body = await req.json()
    if "role_in_team" in body:
        m.role_in_team = body["role_in_team"]
    db.commit()
    return {"ok": True}


@router.post("/teams/{tid}/members")
def add_member(tid: int, d: TeamMemberIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    team = db.query(Team).filter(Team.id == tid).first()
    if not team: raise HTTPException(404)
    existing = db.query(TeamMember).filter(TeamMember.team_id == tid, TeamMember.talent_id == d.talent_id).first()
    if existing: return {"ok": True, "msg": "Already on team"}
    m = TeamMember(team_id=tid, talent_id=d.talent_id, role_in_team=d.role_in_team)
    db.add(m); db.commit()
    return {"ok": True}


@router.delete("/teams/{tid}/members/{mid}")
def remove_member(tid: int, mid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = db.query(TeamMember).filter(TeamMember.id == mid, TeamMember.team_id == tid).first()
    if not m: raise HTTPException(404)
    db.delete(m); db.commit()
    return {"ok": True}


@router.post("/teams/{tid}/members/{mid}/lead")
def toggle_lead(tid: int, mid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = db.query(TeamMember).filter(TeamMember.team_id == tid, TeamMember.id == mid).first()
    if not m: raise HTTPException(404)
    m.is_lead = not m.is_lead
    m.role_in_team = "Lead" if m.is_lead else "Member"
    db.commit()
    return {"ok": True, "is_lead": m.is_lead}


@router.delete("/teams/{tid}", status_code=204)
def del_team(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Team).filter(Team.id == tid).first()
    if not t: raise HTTPException(404)
    db.query(TeamMember).filter(TeamMember.team_id == tid).delete()
    db.delete(t); db.commit()


# ─── Client Teams (assignments) ───
@router.get("/client-teams/{client_id}")
def get_client_teams(client_id: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    assignments = db.query(TalentAssignment).filter(TalentAssignment.client_id == client_id, TalentAssignment.is_active == True).all()
    result = []
    for a in assignments:
        t = db.query(Talent).filter(Talent.id == a.talent_id).first()
        if t:
            result.append({"assignment_id": a.id, "talent_id": t.id, "name": t.full_name, "role": t.role,
                          "department": t.department, "role_on_account": a.role_on_account,
                          "hours_per_week": a.hours_per_week, "score": t.overall_score,
                          "skills": t.skills or [], "avatar": t.avatar_initials or t.full_name[0]})
    return result


@router.post("/client-teams")
def assign_team(d: TeamGroupIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(Client).filter(Client.id == d.client_id).first()
    if not c: raise HTTPException(404, "Client not found")
    added = []
    for tid in d.talent_ids:
        t = db.query(Talent).filter(Talent.id == tid).first()
        if not t: continue
        existing = db.query(TalentAssignment).filter(TalentAssignment.client_id == d.client_id, TalentAssignment.talent_id == tid, TalentAssignment.is_active == True).first()
        if existing: continue
        a = TalentAssignment(talent_id=tid, client_id=d.client_id, role_on_account=t.role or "Team Member",
                             hours_per_week=20, start_date=datetime.utcnow(), is_active=True)
        db.add(a); added.append(t.full_name)
    db.commit()
    return {"assigned": added, "client": c.name, "group": d.group_name}


@router.delete("/client-teams/{assignment_id}")
def remove_from_team(assignment_id: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    a = db.query(TalentAssignment).filter(TalentAssignment.id == assignment_id).first()
    if not a: raise HTTPException(404)
    a.is_active = False; db.commit()
    return {"ok": True}


# ─── Leaderboard ───
@router.get("/leaderboard")
def leaderboard(db: Session = Depends(get_db), u: User = Depends(_auth)):
    talent = db.query(Talent).filter(Talent.status == "active").order_by(Talent.overall_score.desc()).all()
    board = []
    for i, t in enumerate(talent):
        tasks_done = db.query(Task).filter(Task.talent_id == t.id, Task.status == "completed").count()
        tickets_resolved = db.query(Ticket).filter(Ticket.talent_id == t.id, Ticket.status == "resolved").count()
        streak = min(tasks_done, 10)
        board.append({
            "rank": i + 1, "id": t.id, "name": t.full_name, "avatar": t.avatar_initials or t.full_name[0],
            "role": t.role, "department": t.department, "country": t.location_country,
            "score": t.overall_score, "quality": t.quality_score, "productivity": t.productivity_score,
            "reliability": t.reliability_score, "communication": t.communication_score,
            "tasks_done": tasks_done, "tickets_resolved": tickets_resolved,
            "utilization": round(t.current_utilization or 0, 1),
            "hourly_rate": t.hourly_rate or 0, "streak": streak,
            "badge": "🏆" if i == 0 else "🥈" if i == 1 else "🥉" if i == 2 else "⭐" if t.overall_score >= 90 else "",
        })
    return board


# ─── Staff ↔ Talent Conversion ───
@router.post("/staff/{sid}/to-talent")
def staff_to_talent(sid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Convert internal staff member to talent (contractor)"""
    s = db.query(InternalStaff).filter(InternalStaff.id == sid).first()
    if not s: raise HTTPException(404)
    existing = db.query(Talent).filter(Talent.email == s.email).first()
    if existing: return {"ok": True, "message": f"{s.full_name} already exists as talent", "talent_id": existing.id}
    t = Talent(full_name=s.full_name, email=s.email, role=s.role, department=s.department,
               phone=s.phone, location_region=s.location_region, location_country=s.location_country,
               location_city=s.location_city, portal_password_hash=s.portal_password_hash,
               portal_enabled=True, status="active", contract_type="contractor",
               avatar_initials="".join(w[0] for w in s.full_name.split()[:2]).upper(),
               start_date=datetime.utcnow(), notes=f"Converted from staff. {s.notes or ''}")
    base = s.full_name.lower().replace(" ", "-")[:20]
    t.login_id = f"{base}-t"
    db.add(t); db.commit()
    return {"ok": True, "message": f"{s.full_name} converted to talent", "talent_id": t.id}
