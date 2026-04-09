from fastapi import Request, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func as sf
from ..database import get_db
from ..models import User, Client, Talent, Ticket, Task, TaskAssignee, InternalStaff
from ..utils import decode_token
from datetime import datetime


def _auth(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get("access_token")
    if not token:
        a = request.headers.get("Authorization", "")
        if a.startswith("Bearer "): token = a[7:]
    if not token: raise HTTPException(401, "Not authenticated")
    p = decode_token(token)
    if not p: raise HTTPException(401, "Token expired")
    u = db.query(User).filter(User.id == int(p["sub"])).first()
    if not u or not u.is_active: raise HTTPException(401)
    return u


def _cauth(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get("client_token")
    if not token: raise HTTPException(401)
    p = decode_token(token)
    if not p or p.get("type") != "client": raise HTTPException(401)
    return db.query(Client).filter(Client.id == int(p["sub"])).first()


def _tauth(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get("talent_token")
    if not token: raise HTTPException(401)
    p = decode_token(token)
    if not p or p.get("type") != "talent": raise HTTPException(401)
    return db.query(Talent).filter(Talent.id == int(p["sub"])).first()


def _sauth(req: Request, db: Session = Depends(get_db)):
    token = req.cookies.get("staff_token")
    if not token: raise HTTPException(401)
    p = decode_token(token)
    if not p or p.get("type") != "staff": raise HTTPException(401)
    s = db.query(InternalStaff).filter(InternalStaff.id == int(p["sub"])).first()
    if not s: raise HTTPException(401)
    return s


# ─── Computed metrics (real data only) ───
def _metrics(db):
    mrr = float(db.query(sf.coalesce(sf.sum(Client.mrr), 0)).filter(Client.status == "active").scalar())
    ac = db.query(Client).filter(Client.status == "active").count()
    at = db.query(Talent).filter(Talent.status == "active").count()
    tcost = sum(t.hourly_rate * 160 for t in db.query(Talent).filter(Talent.status == "active") if t.hourly_rate)
    margin = ((mrr - tcost) / mrr * 100) if mrr else 0
    ot = db.query(Ticket).filter(Ticket.status.notin_(["resolved", "closed"])).count()
    return {"mrr": mrr, "clients": ac, "talent": at, "tcost": tcost, "margin": margin, "tickets": ot}


def _talent_stats(t, db):
    """Compute real performance stats from actual data"""
    total_tasks = db.query(Task).filter(Task.talent_id == t.id).count()
    completed = db.query(Task).filter(Task.talent_id == t.id, Task.status == "completed").count()
    overdue = db.query(Task).filter(Task.talent_id == t.id, Task.due_date < datetime.utcnow(),
                                     Task.status.notin_(["completed"])).count()
    on_time = db.query(Task).filter(Task.talent_id == t.id, Task.status == "completed",
                                     Task.completed_at <= Task.due_date).count() if completed else 0
    # Collab tasks
    collab_tasks = db.query(TaskAssignee).filter(TaskAssignee.talent_id == t.id).count()
    # Tickets
    tickets_assigned = db.query(Ticket).filter(Ticket.talent_id == t.id).count()
    tickets_resolved = db.query(Ticket).filter(Ticket.talent_id == t.id, Ticket.status == "resolved").count()
    # Utilisation from assignments
    from ..models import TalentAssignment
    assigned_hrs = sum(a.hours_per_week or 0 for a in db.query(TalentAssignment).filter(
        TalentAssignment.talent_id == t.id, TalentAssignment.is_active == True))
    util = round((assigned_hrs / (t.weekly_capacity_hours or 40)) * 100, 1) if t.weekly_capacity_hours else 0
    completion_rate = round((completed / total_tasks * 100), 1) if total_tasks else 0
    on_time_rate = round((on_time / completed * 100), 1) if completed else 0

    return {
        "total_tasks": total_tasks, "completed": completed, "overdue": overdue,
        "completion_rate": completion_rate, "on_time_rate": on_time_rate,
        "collab_tasks": collab_tasks, "utilization": min(util, 100),
        "tickets_assigned": tickets_assigned, "tickets_resolved": tickets_resolved,
        "assigned_hours": assigned_hrs,
    }


# ─── Serializers ───
def _cd(c):
    return {
        "id": c.id, "login_id": c.login_id, "name": c.name, "industry": c.industry,
        "website": c.website, "status": c.status, "tier": c.tier, "mrr": c.mrr or 0,
        "at_risk": c.at_risk, "portal_enabled": c.portal_enabled,
        "primary_contact_name": c.primary_contact_name, "primary_contact_email": c.primary_contact_email,
        "location_region": c.location_region, "location_country": c.location_country, "location_city": c.location_city,
        "languages": c.languages or [], "notes": c.notes,
        "health_score": c.health_score or 80, "csat_score": c.csat_score or 80,
        "sla_compliance": c.sla_compliance or 100,
        "onboarding_progress": c.onboarding_progress or 0,
        "contract_start": c.contract_start.isoformat() if c.contract_start else None,
        "contract_end": c.contract_end.isoformat() if c.contract_end else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def _td(t, db=None):
    d = {
        "id": t.id, "login_id": t.login_id, "full_name": t.full_name, "email": t.email,
        "phone": t.phone, "avatar_initials": t.avatar_initials or (t.full_name or "?")[0],
        "bio": t.bio, "location_region": t.location_region,
        "location_country": t.location_country, "location_city": t.location_city,
        "timezone": t.timezone, "status": t.status, "role": t.role, "department": t.department,
        "hourly_rate": t.hourly_rate or 0, "currency": t.currency,
        "skills": t.skills or [], "languages": t.languages or [], "certifications": t.certifications or [],
        "weekly_capacity_hours": t.weekly_capacity_hours or 40,
        "internet_mbps": t.internet_mbps, "contract_type": t.contract_type,
        "portal_enabled": t.portal_enabled, "notes": t.notes,
        "overall_score": t.overall_score or 70, "quality_score": t.quality_score or 70,
        "productivity_score": t.productivity_score or 70, "reliability_score": t.reliability_score or 70,
        "communication_score": t.communication_score or 70, "current_utilization": t.current_utilization or 0,
        "presence": t.presence or "offline",
        "start_date": t.start_date.isoformat() if t.start_date else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }
    if db:
        stats = _talent_stats(t, db)
        d.update(stats)
    return d


def _tkd(t, db=None):
    d = {
        "id": t.id, "title": t.title, "description": t.description, "client_id": t.client_id,
        "talent_id": t.talent_id, "priority": t.priority, "status": t.status, "task_sop": t.task_sop,
        "due_date": t.due_date.isoformat() if t.due_date else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
        "time_spent_minutes": t.time_spent_minutes or 0, "ai_assigned": t.ai_assigned,
        "sop_id": getattr(t, 'sop_id', None),
        "attached_file_ids": getattr(t, 'attached_file_ids', None) or [],
        "created_by_type": getattr(t, 'created_by_type', None),
        "created_by_name": getattr(t, 'created_by_name', None),
        "last_edited_by_name": getattr(t, 'last_edited_by_name', None),
        "last_edited_at": t.last_edited_at.isoformat() if getattr(t, 'last_edited_at', None) else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }
    if db:
        if t.client_id:
            c = db.query(Client).filter(Client.id == t.client_id).first()
            d["client_name"] = c.name if c else None
        if t.talent_id:
            ta = db.query(Talent).filter(Talent.id == t.talent_id).first()
            d["talent_name"] = ta.full_name if ta else None
        # Collaborators
        d["collaborators"] = [{"talent_id": a.talent_id, "role": a.role,
                               "name": db.query(Talent).filter(Talent.id == a.talent_id).first().full_name
                               if db.query(Talent).filter(Talent.id == a.talent_id).first() else "?"}
                              for a in t.assignees] if hasattr(t, 'assignees') and t.assignees else []
        # Comments count
        d["comment_count"] = len(t.comments) if hasattr(t, 'comments') and t.comments else 0
    return d


def _tid(t):
    return {
        "id": t.id, "ref_code": t.ref_code, "title": t.title, "description": t.description,
        "ticket_type": t.ticket_type, "client_id": t.client_id, "talent_id": t.talent_id,
        "priority": t.priority, "status": t.status, "sla_breached": t.sla_breached,
        "sop_id": getattr(t, 'sop_id', None),
        "ticket_sop": getattr(t, 'ticket_sop', None),
        "attached_file_ids": getattr(t, 'attached_file_ids', None) or [],
        "created_by_type": getattr(t, 'created_by_type', None),
        "created_by_name": getattr(t, 'created_by_name', None),
        "last_edited_by_name": getattr(t, 'last_edited_by_name', None),
        "last_edited_at": t.last_edited_at.isoformat() if getattr(t, 'last_edited_at', None) else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


def _ld(l):
    return {
        "id": l.id, "company_name": l.company_name, "website": l.website, "industry": l.industry,
        "company_size": l.company_size, "contact_name": l.contact_name, "contact_email": l.contact_email,
        "contact_title": l.contact_title, "source": l.source, "status": l.status,
        "score": l.score or 0, "estimated_mrr": l.estimated_mrr or 0, "ai_analysis": l.ai_analysis,
        "notes": l.notes, "next_action": l.next_action,
        "location_region": l.location_region, "location_country": l.location_country,
        "created_at": l.created_at.isoformat() if l.created_at else None,
    }
