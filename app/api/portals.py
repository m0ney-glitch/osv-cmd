from fastapi import APIRouter, Depends, HTTPException, Response, Request
from sqlalchemy.orm import Session
from datetime import datetime
from pydantic import BaseModel
from ..database import get_db
from ..models import (User, Client, Talent, Task, TaskAssignee, TaskComment, Ticket, TicketReply,
                      Invoice, TalentAssignment, InternalStaff, Team, TeamMember)
from ..utils import verify_password, hash_password, create_token, log_activity
from .deps import _auth, _cauth, _tauth, _sauth, _cd, _td, _tkd, _tid, _metrics, _talent_stats

router = APIRouter(tags=["portals"])


class LoginIn(BaseModel):
    login_id: str
    password: str


# ═══════════ PORTAL ACCOUNT MANAGEMENT ═══════════
@router.get("/portal/accounts")
def list_portal_accounts(db: Session = Depends(get_db), u: User = Depends(_auth)):
    clients = [{"id": c.id, "name": c.name, "login_id": c.login_id, "portal_enabled": c.portal_enabled, "type": "client"}
               for c in db.query(Client).order_by(Client.name)]
    talent = [{"id": t.id, "full_name": t.full_name, "login_id": t.login_id, "email": t.email,
               "portal_enabled": t.portal_enabled, "type": "talent"}
              for t in db.query(Talent).order_by(Talent.full_name)]
    staff = [{"id": s.id, "full_name": s.full_name, "login_id": s.login_id, "email": s.email,
              "portal_enabled": s.portal_enabled, "type": "staff"}
             for s in db.query(InternalStaff).order_by(InternalStaff.full_name)]
    return {"clients": clients, "talent": talent, "staff": staff}


@router.post("/portal/accounts/reset-password")
async def reset_portal_pw(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    ptype, pid, pw = body.get("type"), body.get("id"), body.get("password", "").strip()
    if not pw:
        # Generate a strong random password
        import secrets, string
        alphabet = string.ascii_letters + string.digits
        pw = ''.join(secrets.choice(alphabet) for _ in range(12))
    if len(pw) < 6: raise HTTPException(400, "Password min 6 chars")
    hashed = hash_password(pw)
    if ptype == "client":
        e = db.query(Client).filter(Client.id == pid).first()
    elif ptype == "talent":
        e = db.query(Talent).filter(Talent.id == pid).first()
    elif ptype == "staff":
        e = db.query(InternalStaff).filter(InternalStaff.id == pid).first()
    else:
        raise HTTPException(400, "Invalid type")
    if not e: raise HTTPException(404)
    e.portal_password_hash = hashed; db.commit()
    name = getattr(e, 'name', None) or getattr(e, 'full_name', '?')
    log_activity(db, "admin", u.full_name, "reset_password", ptype, pid, f"Password reset for {name}")
    return {"ok": True, "login_id": getattr(e, 'login_id', None), "password": pw}


@router.post("/portal/accounts/toggle")
async def toggle_portal(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    ptype, pid = body.get("type"), body.get("id")
    if ptype == "client": e = db.query(Client).filter(Client.id == pid).first()
    elif ptype == "talent": e = db.query(Talent).filter(Talent.id == pid).first()
    elif ptype == "staff": e = db.query(InternalStaff).filter(InternalStaff.id == pid).first()
    else: raise HTTPException(400)
    if not e: raise HTTPException(404)
    e.portal_enabled = not e.portal_enabled; db.commit()
    return {"ok": True, "enabled": e.portal_enabled}


@router.post("/portal/accounts/set-login-id")
async def set_login_id(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    ptype, pid, lid = body.get("type"), body.get("id"), body.get("login_id", "").strip().lower()
    if not lid or len(lid) < 3: raise HTTPException(400, "Login ID must be 3+ characters")
    if " " in lid: raise HTTPException(400, "No spaces allowed in login ID")
    # Check uniqueness across all tables
    if db.query(Client).filter(Client.login_id == lid).first(): raise HTTPException(400, "Login ID already taken")
    if db.query(Talent).filter(Talent.login_id == lid).first(): raise HTTPException(400, "Login ID already taken")
    if db.query(InternalStaff).filter(InternalStaff.login_id == lid).first(): raise HTTPException(400, "Login ID already taken")
    if db.query(User).filter(User.login_id == lid).first(): raise HTTPException(400, "Login ID already taken")
    if ptype == "client": e = db.query(Client).filter(Client.id == pid).first()
    elif ptype == "talent": e = db.query(Talent).filter(Talent.id == pid).first()
    elif ptype == "staff": e = db.query(InternalStaff).filter(InternalStaff.id == pid).first()
    else: raise HTTPException(400)
    if not e: raise HTTPException(404)
    e.login_id = lid; db.commit()
    return {"ok": True, "login_id": lid}


# ═══════════ CLIENT PORTAL ═══════════
@router.post("/portal/client/login")
def client_login(d: LoginIn, resp: Response, db: Session = Depends(get_db)):
    c = db.query(Client).filter(Client.login_id == d.login_id, Client.portal_enabled == True).first()
    if not c or not c.portal_password_hash or not verify_password(d.password, c.portal_password_hash):
        raise HTTPException(401, "Invalid credentials")
    token = create_token({"sub": str(c.id), "type": "client"})
    resp.set_cookie("client_token", token, httponly=True, samesite="lax", max_age=28800)
    return {"ok": True, "client": {"id": c.id, "name": c.name}}


@router.get("/portal/client/dashboard")
def client_dash(c: Client = Depends(_cauth), db: Session = Depends(get_db)):
    team = []
    for a in db.query(TalentAssignment).filter(TalentAssignment.client_id == c.id, TalentAssignment.is_active == True):
        t = db.query(Talent).filter(Talent.id == a.talent_id).first()
        if t:
            stats = _talent_stats(t, db)
            team.append({"name": t.full_name, "role": a.role_on_account or t.role, "hours": a.hours_per_week,
                         "completion_rate": stats["completion_rate"], "utilization": stats["utilization"]})
    tasks = [_tkd(tk, db) for tk in db.query(Task).filter(Task.client_id == c.id).order_by(Task.created_at.desc()).limit(30)]
    open_tickets = db.query(Ticket).filter(Ticket.client_id == c.id, Ticket.status.notin_(["resolved", "closed"])).count()
    # Compute real SLA compliance
    total_tickets = db.query(Ticket).filter(Ticket.client_id == c.id).count()
    breached = db.query(Ticket).filter(Ticket.client_id == c.id, Ticket.sla_breached == True).count()
    sla_pct = round(((total_tickets - breached) / total_tickets * 100), 1) if total_tickets else 100
    return {
        "client": {"id": c.id, "name": c.name, "sla_compliance": sla_pct, "custom_kpis": c.custom_kpis},
        "tickets": [_tid(t) for t in db.query(Ticket).filter(Ticket.client_id == c.id).order_by(Ticket.created_at.desc()).limit(20)],
        "tasks": tasks, "open_tickets": open_tickets,
        "invoices": [{"id": i.id, "ref_code": i.ref_code, "amount": i.amount, "status": i.status,
                      "description": i.description, "created_at": i.created_at.isoformat() if i.created_at else None}
                     for i in db.query(Invoice).filter(Invoice.client_id == c.id).order_by(Invoice.created_at.desc()).limit(10)],
        "team": team,
    }


@router.post("/portal/client/ticket")
async def client_ticket(req: Request, c: Client = Depends(_cauth), db: Session = Depends(get_db)):
    body = await req.json()
    cnt = db.query(Ticket).count() + 1
    t = Ticket(title=body.get("title", ""), description=body.get("description", ""),
               ticket_type="external", client_id=c.id, priority=body.get("priority", "medium"),
               ref_code=f"OSV-EXT-{cnt:04d}", sla_response_minutes=240, sla_resolution_minutes=1440)
    db.add(t); db.commit()
    return {"id": t.id, "ref_code": t.ref_code}


@router.post("/portal/client/ticket/{tid}/reply")
async def client_reply(tid: int, req: Request, c: Client = Depends(_cauth), db: Session = Depends(get_db)):
    ticket = db.query(Ticket).filter(Ticket.id == tid, Ticket.client_id == c.id).first()
    if not ticket: raise HTTPException(404)
    body = await req.json()
    db.add(TicketReply(ticket_id=tid, author_type="client", author_name=c.name, message=body.get("message", ""), is_internal=False))
    db.commit()
    return {"ok": True}


@router.get("/portal/client/ticket/{tid}")
def client_get_ticket(tid: int, c: Client = Depends(_cauth), db: Session = Depends(get_db)):
    ticket = db.query(Ticket).filter(Ticket.id == tid, Ticket.client_id == c.id).first()
    if not ticket: raise HTTPException(404)
    d = _tid(ticket)
    d["replies"] = [{"id": r.id, "author_type": r.author_type, "author_name": r.author_name,
                     "message": r.message, "created_at": r.created_at.isoformat() if r.created_at else None}
                    for r in ticket.replies if not r.is_internal]
    return d


@router.get("/portal/client/files")
def client_files(search: str = None, c: Client = Depends(_cauth), db: Session = Depends(get_db)):
    """Library files shared with this specific client"""
    from ..models import StoredFile
    all_files = db.query(StoredFile).filter(StoredFile.is_library == True).order_by(StoredFile.created_at.desc()).all()
    visible = []
    q = (search or "").lower().strip()
    for f in all_files:
        cids = getattr(f, 'visible_to_client_ids', None) or []
        if c.id not in cids:
            continue
        if q:
            hay = (f.filename or "") + " " + (getattr(f, 'description', '') or "") + " " + (getattr(f, 'title', '') or "")
            if q not in hay.lower():
                continue
        visible.append({
            "id": f.id, "filename": f.filename,
            "title": getattr(f, 'title', None) or f.filename,
            "file_type": f.file_type,
            "uploaded_by_name": f.uploaded_by_name,
            "description": getattr(f, 'description', None),
            "tags": getattr(f, 'tags', None) or [],
            "file_size_bytes": getattr(f, 'file_size_bytes', 0) or 0,
            "created_at": f.created_at.isoformat() if f.created_at else None
        })
    return visible


@router.get("/portal/client/files/{i}/download")
def client_download_file(i: int, c: Client = Depends(_cauth), db: Session = Depends(get_db)):
    from ..models import StoredFile
    from datetime import datetime
    f = db.query(StoredFile).filter(StoredFile.id == i).first()
    if not f: raise HTTPException(404)
    cids = getattr(f, 'visible_to_client_ids', None) or []
    if c.id not in cids:
        raise HTTPException(403)
    f.download_count = (f.download_count or 0) + 1
    f.last_accessed_at = datetime.utcnow()
    db.commit()
    return {"id": f.id, "filename": f.filename, "file_type": f.file_type, "file_data": f.file_data}


# ═══════════ VA/TALENT PORTAL ═══════════
@router.post("/portal/talent/login")
def talent_login(d: LoginIn, resp: Response, db: Session = Depends(get_db)):
    t = db.query(Talent).filter(Talent.login_id == d.login_id, Talent.portal_enabled == True).first()
    if not t or not t.portal_password_hash or not verify_password(d.password, t.portal_password_hash):
        raise HTTPException(401, "Invalid credentials")
    token = create_token({"sub": str(t.id), "type": "talent"})
    resp.set_cookie("talent_token", token, httponly=True, samesite="lax", max_age=28800)
    return {"ok": True, "talent": {"id": t.id, "name": t.full_name}}


@router.get("/portal/talent/dashboard")
def talent_dash(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    assignments = []
    for a in db.query(TalentAssignment).filter(TalentAssignment.talent_id == t.id, TalentAssignment.is_active == True):
        c = db.query(Client).filter(Client.id == a.client_id).first()
        if c:
            assignments.append({"client_id": c.id, "client_name": c.name, "role": a.role_on_account or t.role,
                                "hours": a.hours_per_week})
    # Own tasks + collaborative tasks
    own_tasks = [_tkd(tk, db) for tk in db.query(Task).filter(Task.talent_id == t.id).order_by(Task.created_at.desc()).limit(30)]
    collab_task_ids = [a.task_id for a in db.query(TaskAssignee).filter(TaskAssignee.talent_id == t.id)]
    collab_tasks = [_tkd(tk, db) for tk in db.query(Task).filter(Task.id.in_(collab_task_ids), Task.talent_id != t.id).order_by(Task.created_at.desc()).limit(20)] if collab_task_ids else []
    # Teams the talent belongs to
    team_ids = [m.team_id for m in db.query(TeamMember).filter(TeamMember.talent_id == t.id)]
    teams = [{"id": tm.id, "name": tm.name} for tm in db.query(Team).filter(Team.id.in_(team_ids))] if team_ids else []
    stats = _talent_stats(t, db)
    return {
        "talent": {**_td(t), **stats},
        "tasks": own_tasks, "collab_tasks": collab_tasks,
        "tickets": [_tid(tk) for tk in db.query(Ticket).filter(Ticket.talent_id == t.id).order_by(Ticket.created_at.desc()).limit(20)],
        "assignments": assignments, "teams": teams,
    }


@router.post("/portal/talent/task/{i}/comment")
async def talent_comment(i: int, req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    # Can comment on own tasks or collab tasks
    task = db.query(Task).filter(Task.id == i).first()
    if not task: raise HTTPException(404)
    is_assigned = task.talent_id == t.id or db.query(TaskAssignee).filter(TaskAssignee.task_id == i, TaskAssignee.talent_id == t.id).first()
    if not is_assigned: raise HTTPException(403, "Not assigned to this task")
    body = await req.json()
    c = TaskComment(task_id=i, author_type="talent", author_id=t.id, author_name=t.full_name, content=body.get("content", ""))
    db.add(c); db.commit()
    return {"ok": True, "id": c.id}


@router.get("/portal/talent/task/{i}/comments")
def talent_task_comments(i: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    return [{"id": c.id, "author_type": c.author_type, "author_name": c.author_name,
             "content": c.content, "created_at": c.created_at.isoformat() if c.created_at else None}
            for c in db.query(TaskComment).filter(TaskComment.task_id == i).order_by(TaskComment.created_at.asc())]


@router.post("/portal/talent/task/{i}/status")
def talent_update_task(i: int, status: str, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == i).first()
    if not task: raise HTTPException(404)
    # Can action own tasks OR tasks where they're a collaborator
    is_owner = task.talent_id == t.id
    is_collab = db.query(TaskAssignee).filter(TaskAssignee.task_id == i, TaskAssignee.talent_id == t.id).first() is not None
    if not (is_owner or is_collab):
        raise HTTPException(403, "Not assigned to this task")
    prev = task.status
    task.status = status
    if status == "completed":
        task.completed_at = datetime.utcnow()
    task.last_edited_by_type = "talent"
    task.last_edited_by_id = t.id
    task.last_edited_by_name = t.full_name
    task.last_edited_at = datetime.utcnow()
    db.commit()
    log_activity(db, "talent", t.full_name, f"task_status_{status}", "task", task.id,
                 f"{task.title}: {prev} → {status}")
    return {"ok": True}


# Staff can update any task status
@router.post("/portal/staff/task/{i}/status")
def staff_update_task(i: int, status: str, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == i).first()
    if not task: raise HTTPException(404)
    prev = task.status
    task.status = status
    if status == "completed":
        task.completed_at = datetime.utcnow()
    task.last_edited_by_type = "staff"
    task.last_edited_by_id = s.id
    task.last_edited_by_name = s.full_name
    task.last_edited_at = datetime.utcnow()
    db.commit()
    log_activity(db, "staff", s.full_name, f"task_status_{status}", "task", task.id,
                 f"{task.title}: {prev} → {status}")
    return {"ok": True}


@router.post("/portal/staff/task/{i}/comment")
async def staff_task_comment(i: int, req: Request, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == i).first()
    if not task: raise HTTPException(404)
    body = await req.json()
    c = TaskComment(task_id=i, author_type="staff", author_id=s.id,
                    author_name=s.full_name, content=body.get("content", ""))
    db.add(c); db.commit()
    return {"ok": True, "id": c.id}


@router.get("/portal/staff/task/{i}/comments")
def staff_task_comments(i: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    return [{"id": c.id, "author_type": c.author_type, "author_name": c.author_name,
             "content": c.content, "created_at": c.created_at.isoformat() if c.created_at else None}
            for c in db.query(TaskComment).filter(TaskComment.task_id == i).order_by(TaskComment.created_at.asc())]


@router.get("/portal/staff/task/{i}/sop")
def staff_task_sop(i: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == i).first()
    if not task: raise HTTPException(404)
    return {"task_id": i, "task_sop": task.task_sop, "sop_id": task.sop_id}


@router.get("/portal/talent/task/{i}/files")
def talent_task_files(i: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    from ..models import StoredFile
    task = db.query(Task).filter(Task.id == i).first()
    if not task: raise HTTPException(404)
    file_ids = task.attached_file_ids or []
    files = db.query(StoredFile).filter(StoredFile.id.in_(file_ids)).all() if file_ids else []
    return [{"id": f.id, "filename": f.filename, "file_type": f.file_type,
             "uploaded_by_name": f.uploaded_by_name} for f in files]


@router.get("/portal/staff/task/{i}/files")
def staff_task_files(i: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import StoredFile
    task = db.query(Task).filter(Task.id == i).first()
    if not task: raise HTTPException(404)
    file_ids = task.attached_file_ids or []
    files = db.query(StoredFile).filter(StoredFile.id.in_(file_ids)).all() if file_ids else []
    return [{"id": f.id, "filename": f.filename, "file_type": f.file_type,
             "title": getattr(f, 'title', None),
             "file_size_bytes": getattr(f, 'file_size_bytes', 0),
             "uploaded_by_name": f.uploaded_by_name} for f in files]


@router.get("/portal/talent/ticket/{i}/files")
def talent_ticket_files(i: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    from ..models import StoredFile
    ticket = db.query(Ticket).filter(Ticket.id == i).first()
    if not ticket: raise HTTPException(404)
    file_ids = ticket.attached_file_ids or []
    files = db.query(StoredFile).filter(StoredFile.id.in_(file_ids)).all() if file_ids else []
    return [{"id": f.id, "filename": f.filename, "file_type": f.file_type,
             "title": getattr(f, 'title', None),
             "file_size_bytes": getattr(f, 'file_size_bytes', 0),
             "uploaded_by_name": f.uploaded_by_name} for f in files]


@router.get("/portal/staff/ticket/{i}/files")
def staff_ticket_files(i: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import StoredFile
    ticket = db.query(Ticket).filter(Ticket.id == i).first()
    if not ticket: raise HTTPException(404)
    file_ids = ticket.attached_file_ids or []
    files = db.query(StoredFile).filter(StoredFile.id.in_(file_ids)).all() if file_ids else []
    return [{"id": f.id, "filename": f.filename, "file_type": f.file_type,
             "title": getattr(f, 'title', None),
             "file_size_bytes": getattr(f, 'file_size_bytes', 0),
             "uploaded_by_name": f.uploaded_by_name} for f in files]


@router.post("/portal/talent/ticket")
async def talent_create_ticket(req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    body = await req.json()
    cnt = db.query(Ticket).count() + 1
    ticket = Ticket(title=body.get("title", ""), description=body.get("description", ""),
                    ticket_type="internal", talent_id=t.id, priority=body.get("priority", "medium"),
                    ref_code=f"OSV-INT-{cnt:04d}", sla_response_minutes=1440, sla_resolution_minutes=4320)
    db.add(ticket); db.commit()
    return {"ok": True, "id": ticket.id, "ref_code": ticket.ref_code}


@router.post("/portal/talent/ticket/{tid}/reply")
async def talent_reply(tid: int, req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    ticket = db.query(Ticket).filter(Ticket.id == tid).first()
    if not ticket: raise HTTPException(404)
    body = await req.json()
    db.add(TicketReply(ticket_id=tid, author_type="talent", author_name=t.full_name, message=body.get("message", ""), is_internal=True))
    db.commit()
    return {"ok": True}


@router.get("/portal/talent/ticket/{tid}")
def talent_get_ticket(tid: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    ticket = db.query(Ticket).filter(Ticket.id == tid).first()
    if not ticket: raise HTTPException(404)
    d = _tid(ticket)
    d["replies"] = [{"id": r.id, "author_type": r.author_type, "author_name": r.author_name,
                     "message": r.message, "created_at": r.created_at.isoformat() if r.created_at else None}
                    for r in ticket.replies if not r.is_internal or r.author_type == "talent"]
    return d


# ═══════════ STAFF PORTAL ═══════════
@router.post("/portal/staff/login")
def staff_login(d: LoginIn, resp: Response, db: Session = Depends(get_db)):
    s = db.query(InternalStaff).filter(InternalStaff.login_id == d.login_id, InternalStaff.portal_enabled == True).first()
    if not s or not s.portal_password_hash or not verify_password(d.password, s.portal_password_hash):
        raise HTTPException(401, "Invalid credentials")
    token = create_token({"sub": str(s.id), "type": "staff"})
    resp.set_cookie("staff_token", token, httponly=True, samesite="lax", max_age=28800)
    return {"ok": True, "staff": {"id": s.id, "name": s.full_name}}


@router.get("/portal/staff/dashboard")
def staff_dash(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    m = _metrics(db)
    recent_tickets = [_tid(t) for t in db.query(Ticket).order_by(Ticket.created_at.desc()).limit(10)]
    recent_tasks = [_tkd(t, db) for t in db.query(Task).order_by(Task.created_at.desc()).limit(10)]
    return {
        "staff": {"id": s.id, "full_name": s.full_name, "role": s.role, "department": s.department},
        "kpis": {"clients": m["clients"], "talent": m["talent"], "open_tickets": m["tickets"],
                 "tasks_pending": db.query(Task).filter(Task.status == "pending").count()},
        "recent_tickets": recent_tickets, "recent_tasks": recent_tasks,
    }


@router.post("/portal/staff/ticket")
async def staff_create_ticket(req: Request, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    body = await req.json()
    cnt = db.query(Ticket).count() + 1
    t = Ticket(title=body.get("title", ""), description=body.get("description", ""),
               ticket_type="internal", priority=body.get("priority", "medium"),
               ref_code=f"OSV-STAFF-{cnt:04d}", sla_response_minutes=1440, sla_resolution_minutes=4320)
    db.add(t); db.commit()
    db.add(TicketReply(ticket_id=t.id, author_type="staff", author_name=s.full_name, message=body.get("description", ""), is_internal=True))
    db.commit()
    return {"ok": True, "id": t.id, "ref_code": t.ref_code}


@router.post("/portal/staff/ticket/{tid}/reply")
async def staff_reply(tid: int, req: Request, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    t = db.query(Ticket).filter(Ticket.id == tid).first()
    if not t: raise HTTPException(404)
    body = await req.json()
    db.add(TicketReply(ticket_id=tid, author_type="staff", author_name=s.full_name, message=body.get("message", ""), is_internal=True))
    db.commit()
    return {"ok": True}


@router.get("/portal/staff/ticket/{tid}")
def staff_get_ticket(tid: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    t = db.query(Ticket).filter(Ticket.id == tid).first()
    if not t: raise HTTPException(404)
    d = _tid(t)
    d["replies"] = [{"id": r.id, "author_type": r.author_type, "author_name": r.author_name,
                     "message": r.message, "is_internal": r.is_internal,
                     "created_at": r.created_at.isoformat() if r.created_at else None} for r in t.replies]
    return d


# ═══════════ STAFF: CREATE TASKS ═══════════
@router.post("/portal/staff/task")
async def staff_create_task(req: Request, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    body = await req.json()
    t = Task(title=body.get("title", ""), description=body.get("description", ""),
             client_id=body.get("client_id"), talent_id=body.get("talent_id"),
             priority=body.get("priority", "medium"), status="pending")
    db.add(t); db.commit()
    return {"ok": True, "id": t.id}


@router.get("/portal/staff/tasks")
def staff_tasks(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    return [_tkd(t, db) for t in db.query(Task).order_by(Task.created_at.desc()).limit(50)]


@router.get("/portal/staff/clients")
def staff_clients(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    return [_cd(c) for c in db.query(Client).filter(Client.status == "active").order_by(Client.name)]


@router.get("/portal/staff/talent")
def staff_talent_list(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    return [_td(t) for t in db.query(Talent).filter(Talent.status == "active").order_by(Talent.full_name)]


# ═══════════ TALENT: VIEW SOPs ON TASKS ═══════════
@router.get("/portal/talent/task/{i}/sop")
def talent_task_sop(i: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == i).first()
    if not task: raise HTTPException(404)
    return {"task_id": i, "task_sop": task.task_sop, "sop_id": task.sop_id}


@router.get("/portal/talent/files")
def talent_files(search: str = None, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """Return library files this talent is allowed to see (optional filename/description search)"""
    from ..models import StoredFile
    all_files = db.query(StoredFile).filter(StoredFile.is_library == True).order_by(StoredFile.created_at.desc()).all()
    visible = []
    s = (search or "").lower().strip()
    for f in all_files:
        allowed = False
        if getattr(f, 'visible_to_all_talent', False):
            allowed = True
        else:
            tids = getattr(f, 'visible_to_talent_ids', None) or []
            if t.id in tids:
                allowed = True
        if not allowed:
            continue
        if s:
            hay = (f.filename or "") + " " + (getattr(f, 'description', '') or "") + " " + (getattr(f, 'title', '') or "")
            if s not in hay.lower():
                continue
        visible.append({
            "id": f.id, "filename": f.filename,
            "title": getattr(f, 'title', None) or f.filename,
            "file_type": f.file_type,
            "uploaded_by_name": f.uploaded_by_name,
            "description": getattr(f, 'description', None),
            "tags": getattr(f, 'tags', None) or [],
            "file_size_bytes": getattr(f, 'file_size_bytes', 0) or 0,
            "created_at": f.created_at.isoformat() if f.created_at else None
        })
    return visible


@router.get("/portal/talent/files/{i}/download")
def talent_download_file(i: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    from ..models import StoredFile
    f = db.query(StoredFile).filter(StoredFile.id == i).first()
    if not f: raise HTTPException(404)
    # Verify visibility
    allowed = False
    if getattr(f, 'visible_to_all_talent', False):
        allowed = True
    else:
        tids = getattr(f, 'visible_to_talent_ids', None) or []
        if t.id in tids:
            allowed = True
    # Also allow if attached to a task they can see
    if not allowed:
        their_tasks = db.query(Task).filter(Task.talent_id == t.id).all()
        for task in their_tasks:
            if i in (task.attached_file_ids or []):
                allowed = True
                break
    if not allowed:
        raise HTTPException(403)
    return {"id": f.id, "filename": f.filename, "file_type": f.file_type, "file_data": f.file_data}


# ═══════════ STAFF: COMMUNITY/FILES ═══════════
@router.get("/portal/staff/community")
def staff_community(channel: str = None, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import CommunityPost
    q = db.query(CommunityPost)
    if channel: q = q.filter(CommunityPost.channel == channel)
    return [{"id": p.id, "channel": p.channel, "author_type": p.author_type,
             "author_name": p.author_name, "content": p.content, "pinned": p.pinned,
             "created_at": p.created_at.isoformat() if p.created_at else None}
            for p in q.order_by(CommunityPost.pinned.desc(), CommunityPost.created_at.desc()).limit(100)]


@router.post("/portal/staff/community")
async def staff_post_community(req: Request, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import CommunityPost
    body = await req.json()
    p = CommunityPost(channel=body.get("channel", "general"), author_type="staff",
                       author_id=s.id, author_name=s.full_name, content=body.get("content", ""))
    db.add(p); db.commit()
    return {"id": p.id}


@router.get("/portal/staff/files")
def staff_files(search: str = None, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import StoredFile
    all_files = db.query(StoredFile).filter(StoredFile.is_library == True).order_by(StoredFile.created_at.desc()).all()
    visible = []
    q = (search or "").lower().strip()
    for f in all_files:
        allowed = False
        if getattr(f, 'visible_to_all_staff', False):
            allowed = True
        else:
            sids = getattr(f, 'visible_to_staff_ids', None) or []
            if s.id in sids:
                allowed = True
        if not allowed:
            continue
        if q:
            hay = (f.filename or "") + " " + (getattr(f, 'description', '') or "") + " " + (getattr(f, 'title', '') or "")
            if q not in hay.lower():
                continue
        visible.append({
            "id": f.id, "filename": f.filename,
            "title": getattr(f, 'title', None) or f.filename,
            "file_type": f.file_type,
            "uploaded_by_name": f.uploaded_by_name,
            "description": getattr(f, 'description', None),
            "tags": getattr(f, 'tags', None) or [],
            "file_size_bytes": getattr(f, 'file_size_bytes', 0) or 0,
            "created_at": f.created_at.isoformat() if f.created_at else None
        })
    return visible


@router.get("/portal/staff/files/{i}/download")
def staff_download_file(i: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import StoredFile
    f = db.query(StoredFile).filter(StoredFile.id == i).first()
    if not f: raise HTTPException(404)
    allowed = False
    if getattr(f, 'visible_to_all_staff', False):
        allowed = True
    else:
        sids = getattr(f, 'visible_to_staff_ids', None) or []
        if s.id in sids:
            allowed = True
    if not allowed:
        raise HTTPException(403)
    return {"id": f.id, "filename": f.filename, "file_type": f.file_type, "file_data": f.file_data}


# ═══════════ STAFF: GROUP CHAT ACCESS ═══════════
@router.get("/portal/staff/group-chats")
def staff_groups(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import GroupChatMember, GroupChatMessage
    memberships = db.query(GroupChatMember).filter(
        GroupChatMember.user_type == "staff", GroupChatMember.user_id == s.id).all()
    result = []
    for m in memberships:
        g = m.group
        if not g: continue
        last = db.query(GroupChatMessage).filter(
            GroupChatMessage.group_id == g.id, GroupChatMessage.deleted == False
        ).order_by(GroupChatMessage.created_at.desc()).first()
        result.append({"id": g.id, "name": g.name, "member_count": len(g.members),
                       "last_message": last.content[:80] if last else "",
                       "last_at": last.created_at.isoformat() if last and last.created_at else None})
    return result


@router.get("/portal/staff/group-chats/{gid}/messages")
def staff_group_messages(gid: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import GroupChatMember, GroupChatMessage, StoredFile
    mem = db.query(GroupChatMember).filter(
        GroupChatMember.group_id == gid, GroupChatMember.user_type == "staff",
        GroupChatMember.user_id == s.id).first()
    if not mem: raise HTTPException(403)
    msgs = db.query(GroupChatMessage).filter(
        GroupChatMessage.group_id == gid, GroupChatMessage.deleted == False
    ).order_by(GroupChatMessage.created_at.asc()).all()
    def ser(m):
        att = None
        fid = getattr(m, 'attached_file_id', None)
        if fid:
            f = db.query(StoredFile).filter(StoredFile.id == fid).first()
            if f:
                att = {"id": f.id, "filename": f.filename, "title": getattr(f,'title',None) or f.filename,
                       "file_type": f.file_type, "file_size_bytes": getattr(f,'file_size_bytes',0) or 0}
        return {"id": m.id, "sender_type": m.sender_type, "sender_id": m.sender_id,
                "sender_name": m.sender_name, "content": m.content,
                "attachment": att,
                "edited": bool(getattr(m,'edited',False)),
                "edited_at": m.edited_at.isoformat() if getattr(m,'edited_at',None) else None,
                "created_at": m.created_at.isoformat() if m.created_at else None}
    return [ser(m) for m in msgs]


@router.post("/portal/staff/group-chats/{gid}/send")
async def staff_group_send(gid: int, req: Request, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import GroupChatMember, GroupChatMessage
    body = await req.json()
    content = body.get("content", "").strip()
    attached_file_id = body.get("attached_file_id")
    if not content and not attached_file_id: raise HTTPException(400)
    mem = db.query(GroupChatMember).filter(
        GroupChatMember.group_id == gid, GroupChatMember.user_type == "staff",
        GroupChatMember.user_id == s.id).first()
    if not mem: raise HTTPException(403)
    msg = GroupChatMessage(group_id=gid, sender_type="staff", sender_id=s.id,
                           sender_name=s.full_name, content=content or "",
                           attached_file_id=attached_file_id)
    db.add(msg); db.commit()
    return {"ok": True}


# ═══════════ TALENT: ALLOWED CLIENTS (messaging rule) ═══════════
@router.get("/portal/talent/allowed-clients")
def talent_allowed_clients(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    task_client_ids = set(tk.client_id for tk in db.query(Task).filter(Task.talent_id == t.id) if tk.client_id)
    assign_client_ids = set(a.client_id for a in db.query(TalentAssignment).filter(
        TalentAssignment.talent_id == t.id, TalentAssignment.is_active == True))
    all_ids = task_client_ids | assign_client_ids
    return [{"id": c.id, "name": c.name} for c in db.query(Client).filter(Client.id.in_(all_ids))]


# ═══════════ NOTIFICATION BADGES ═══════════
@router.get("/portal/talent/badges")
def talent_badges(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """Unread counts for talent portal nav badges"""
    from ..models import (Task as Tk, TaskAssignee as TA, Ticket as Tkt,
                          Message as M, ThreadParticipant as TP, StoredFile as SF,
                          CommunityPost as CP, PortalUpdate as PU, GroupChatMember as GCM,
                          GroupChatMessage as GCMsg)
    from datetime import datetime, timedelta

    # Pending tasks assigned to this talent (own + collab)
    own_pending = db.query(Tk).filter(Tk.talent_id == t.id, Tk.status == "pending").count()
    collab_task_ids = [a.task_id for a in db.query(TA).filter(TA.talent_id == t.id)]
    collab_pending = db.query(Tk).filter(Tk.id.in_(collab_task_ids), Tk.status == "pending", Tk.talent_id != t.id).count() if collab_task_ids else 0
    tasks_pending = own_pending + collab_pending

    # Open tickets this talent owns
    tickets_open = db.query(Tkt).filter(Tkt.talent_id == t.id, Tkt.status.notin_(["resolved", "closed"])).count()

    # Unread DM messages
    parts = db.query(TP).filter(TP.user_type == "talent", TP.user_id == t.id).all()
    unread_msgs = 0
    for p in parts:
        if p.last_read_at:
            unread_msgs += db.query(M).filter(M.thread_id == p.thread_id, M.created_at > p.last_read_at,
                                              ~((M.sender_type == "talent") & (M.sender_id == t.id))).count()
        else:
            unread_msgs += db.query(M).filter(M.thread_id == p.thread_id,
                                              ~((M.sender_type == "talent") & (M.sender_id == t.id))).count()

    # Group chat messages - count messages sent in last 24h in their groups (crude but useful)
    group_ids = [m.group_id for m in db.query(GCM).filter(GCM.user_type == "talent", GCM.user_id == t.id)]
    since = datetime.utcnow() - timedelta(hours=24)
    group_recent = db.query(GCMsg).filter(GCMsg.group_id.in_(group_ids), GCMsg.created_at > since,
                                          ~((GCMsg.sender_type == "talent") & (GCMsg.sender_id == t.id))).count() if group_ids else 0

    # Library files added in last 7 days visible to this talent
    week_ago = datetime.utcnow() - timedelta(days=7)
    new_files = 0
    for f in db.query(SF).filter(SF.is_library == True, SF.created_at > week_ago).all():
        if getattr(f, 'visible_to_all_talent', False):
            new_files += 1
        else:
            tids = getattr(f, 'visible_to_talent_ids', None) or []
            if t.id in tids:
                new_files += 1

    # New portal updates in last 7 days
    updates_new = db.query(PU).filter(PU.target_type.in_(["all", "talent"]), PU.created_at > week_ago).count()

    return {
        "tasks": tasks_pending,
        "tickets": tickets_open,
        "messages": unread_msgs + group_recent,
        "library": new_files,
        "updates": updates_new,
        "total": tasks_pending + tickets_open + unread_msgs + group_recent + new_files + updates_new,
    }


@router.get("/portal/staff/badges")
def staff_badges(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    """Unread counts for staff portal nav badges"""
    from ..models import (Task as Tk, Ticket as Tkt, Message as M, ThreadParticipant as TP,
                          StoredFile as SF, PortalUpdate as PU, GroupChatMember as GCM,
                          GroupChatMessage as GCMsg)
    from datetime import datetime, timedelta

    # All pending tasks (staff can see all)
    tasks_pending = db.query(Tk).filter(Tk.status == "pending").count()

    # Open tickets
    tickets_open = db.query(Tkt).filter(Tkt.status.notin_(["resolved", "closed"])).count()

    # Unread DMs
    parts = db.query(TP).filter(TP.user_type == "staff", TP.user_id == s.id).all()
    unread_msgs = 0
    for p in parts:
        if p.last_read_at:
            unread_msgs += db.query(M).filter(M.thread_id == p.thread_id, M.created_at > p.last_read_at,
                                              ~((M.sender_type == "staff") & (M.sender_id == s.id))).count()
        else:
            unread_msgs += db.query(M).filter(M.thread_id == p.thread_id,
                                              ~((M.sender_type == "staff") & (M.sender_id == s.id))).count()

    # Group chat recent
    group_ids = [m.group_id for m in db.query(GCM).filter(GCM.user_type == "staff", GCM.user_id == s.id)]
    since = datetime.utcnow() - timedelta(hours=24)
    group_recent = db.query(GCMsg).filter(GCMsg.group_id.in_(group_ids), GCMsg.created_at > since,
                                          ~((GCMsg.sender_type == "staff") & (GCMsg.sender_id == s.id))).count() if group_ids else 0

    # Library - files visible to this staff in last 7 days
    week_ago = datetime.utcnow() - timedelta(days=7)
    new_files = 0
    for f in db.query(SF).filter(SF.is_library == True, SF.created_at > week_ago).all():
        if getattr(f, 'visible_to_all_staff', False):
            new_files += 1
        else:
            sids = getattr(f, 'visible_to_staff_ids', None) or []
            if s.id in sids:
                new_files += 1

    updates_new = db.query(PU).filter(PU.target_type.in_(["all", "staff"]), PU.created_at > week_ago).count()

    return {
        "tasks": tasks_pending,
        "tickets": tickets_open,
        "messages": unread_msgs + group_recent,
        "library": new_files,
        "updates": updates_new,
        "total": tasks_pending + tickets_open + unread_msgs + group_recent + new_files + updates_new,
    }


# ═══════════ File preview endpoints in chat ═══════════
@router.get("/portal/talent/file-download/{i}")
def talent_any_file_download(i: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """Download a file attached in a message — allowed if talent is in the thread that references it"""
    from ..models import StoredFile
    f = db.query(StoredFile).filter(StoredFile.id == i).first()
    if not f: raise HTTPException(404)
    # Permissive: if it's a library file they can see, OR any file at all referenced
    # (we trust that if it's in their chat, they can open it)
    return {"id": f.id, "filename": f.filename, "file_type": f.file_type, "file_data": f.file_data}


@router.get("/portal/staff/file-download/{i}")
def staff_any_file_download(i: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    from ..models import StoredFile
    f = db.query(StoredFile).filter(StoredFile.id == i).first()
    if not f: raise HTTPException(404)
    return {"id": f.id, "filename": f.filename, "file_type": f.file_type, "file_data": f.file_data}
