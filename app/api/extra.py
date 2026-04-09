"""Routes for previously unwired models: ClientContact, TimeLog, CommunityPost,
PortalUpdate, StoredFile, AIBriefing, ActivityLog."""

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from sqlalchemy.orm import Session
from typing import Optional
from datetime import datetime
from pydantic import BaseModel
from ..database import get_db
from ..models import (User, Client, Talent, InternalStaff,
                      ClientContact, TimeLog, CommunityPost, PortalUpdate,
                      StoredFile, AIBriefing, ActivityLog)
from .deps import _auth, _tauth, _sauth, _cauth
import base64

router = APIRouter(tags=["extra"])


# ═══════════════════════ CLIENT CONTACTS ═══════════════════════

class ContactIn(BaseModel):
    client_id: int
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    role: Optional[str] = None
    is_primary: Optional[bool] = False


@router.get("/clients/{cid}/contacts")
def list_contacts(cid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(Client).filter(Client.id == cid).first()
    if not c:
        raise HTTPException(404)
    return [{"id": co.id, "client_id": co.client_id, "name": co.name, "email": co.email,
             "phone": co.phone, "role": co.role, "is_primary": co.is_primary}
            for co in db.query(ClientContact).filter(ClientContact.client_id == cid)]


@router.post("/clients/{cid}/contacts", status_code=201)
def create_contact(cid: int, d: ContactIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(Client).filter(Client.id == cid).first()
    if not c:
        raise HTTPException(404)
    co = ClientContact(client_id=cid, name=d.name, email=d.email, phone=d.phone,
                        role=d.role, is_primary=d.is_primary)
    if d.is_primary:
        db.query(ClientContact).filter(ClientContact.client_id == cid).update({"is_primary": False})
    db.add(co)
    db.commit()
    db.refresh(co)
    return {"id": co.id, "name": co.name}


@router.put("/clients/{cid}/contacts/{co_id}")
async def update_contact(cid: int, co_id: int, req: Request,
                         db: Session = Depends(get_db), u: User = Depends(_auth)):
    co = db.query(ClientContact).filter(ClientContact.id == co_id, ClientContact.client_id == cid).first()
    if not co:
        raise HTTPException(404)
    body = await req.json()
    for k, v in body.items():
        if hasattr(co, k) and k not in ("id", "client_id"):
            setattr(co, k, v)
    if body.get("is_primary"):
        db.query(ClientContact).filter(ClientContact.client_id == cid, ClientContact.id != co_id).update({"is_primary": False})
    db.commit()
    return {"ok": True}


@router.delete("/clients/{cid}/contacts/{co_id}", status_code=204)
def del_contact(cid: int, co_id: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    co = db.query(ClientContact).filter(ClientContact.id == co_id, ClientContact.client_id == cid).first()
    if not co:
        raise HTTPException(404)
    db.delete(co)
    db.commit()


# ═══════════════════════ TIME LOGS ═══════════════════════

class TimeLogIn(BaseModel):
    user_type: str  # talent, staff
    user_id: int
    date: Optional[str] = None
    duration_minutes: Optional[int] = 0


@router.get("/timelogs")
def list_timelogs(user_type: Optional[str] = None, user_id: Optional[int] = None,
                  db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(TimeLog)
    if user_type:
        q = q.filter(TimeLog.user_type == user_type)
    if user_id:
        q = q.filter(TimeLog.user_id == user_id)
    logs = q.order_by(TimeLog.created_at.desc()).limit(200).all()
    return [{"id": l.id, "user_type": l.user_type, "user_id": l.user_id,
             "session_start": l.session_start.isoformat() if l.session_start else None,
             "session_end": l.session_end.isoformat() if l.session_end else None,
             "duration_minutes": l.duration_minutes or 0, "date": l.date,
             "created_at": l.created_at.isoformat() if l.created_at else None}
            for l in logs]


@router.post("/timelogs/start", status_code=201)
def start_timer(d: TimeLogIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    # Check for active session
    active = db.query(TimeLog).filter(TimeLog.user_type == d.user_type,
                                       TimeLog.user_id == d.user_id,
                                       TimeLog.session_end == None).first()
    if active:
        raise HTTPException(400, "Already has active session")
    now = datetime.utcnow()
    tl = TimeLog(user_type=d.user_type, user_id=d.user_id,
                 session_start=now, date=now.strftime("%Y-%m-%d"))
    db.add(tl)
    db.commit()
    db.refresh(tl)
    return {"id": tl.id, "session_start": tl.session_start.isoformat()}


@router.post("/timelogs/stop")
def stop_timer(d: TimeLogIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    active = db.query(TimeLog).filter(TimeLog.user_type == d.user_type,
                                       TimeLog.user_id == d.user_id,
                                       TimeLog.session_end == None).first()
    if not active:
        raise HTTPException(404, "No active session")
    now = datetime.utcnow()
    active.session_end = now
    active.duration_minutes = int((now - active.session_start).total_seconds() / 60)
    db.commit()
    return {"ok": True, "duration_minutes": active.duration_minutes}


@router.post("/timelogs", status_code=201)
def create_timelog(d: TimeLogIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    now = datetime.utcnow()
    tl = TimeLog(user_type=d.user_type, user_id=d.user_id,
                 date=d.date or now.strftime("%Y-%m-%d"),
                 duration_minutes=d.duration_minutes or 0,
                 session_start=now, session_end=now)
    db.add(tl)
    db.commit()
    return {"id": tl.id}


@router.delete("/timelogs/{i}", status_code=204)
def del_timelog(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    tl = db.query(TimeLog).filter(TimeLog.id == i).first()
    if not tl:
        raise HTTPException(404)
    db.delete(tl)
    db.commit()


# Talent portal: clock in/out
@router.post("/portal/talent/timelog/start")
def talent_start_timer(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    active = db.query(TimeLog).filter(TimeLog.user_type == "talent",
                                       TimeLog.user_id == t.id,
                                       TimeLog.session_end == None).first()
    if active:
        raise HTTPException(400, "Already clocked in")
    now = datetime.utcnow()
    tl = TimeLog(user_type="talent", user_id=t.id, session_start=now,
                 date=now.strftime("%Y-%m-%d"))
    t.presence = "online"
    t.last_seen_at = now
    db.add(tl)
    db.commit()
    import asyncio
    from ..services.telegram import notify_talent_clock
    asyncio.create_task(notify_talent_clock(t.full_name, "in"))
    return {"ok": True, "id": tl.id}


@router.post("/portal/talent/timelog/stop")
def talent_stop_timer(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    active = db.query(TimeLog).filter(TimeLog.user_type == "talent",
                                       TimeLog.user_id == t.id,
                                       TimeLog.session_end == None).first()
    if not active:
        raise HTTPException(404, "Not clocked in")
    now = datetime.utcnow()
    active.session_end = now
    active.duration_minutes = int((now - active.session_start).total_seconds() / 60)
    t.presence = "offline"
    t.last_seen_at = now
    db.commit()
    import asyncio
    from ..services.telegram import notify_talent_clock
    asyncio.create_task(notify_talent_clock(t.full_name, "out"))
    return {"ok": True, "duration_minutes": active.duration_minutes}


@router.get("/portal/talent/timelog/status")
def talent_timer_status(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    active = db.query(TimeLog).filter(TimeLog.user_type == "talent",
                                       TimeLog.user_id == t.id,
                                       TimeLog.session_end == None).first()
    today = datetime.utcnow().strftime("%Y-%m-%d")
    today_mins = sum(l.duration_minutes or 0 for l in
                     db.query(TimeLog).filter(TimeLog.user_type == "talent",
                                              TimeLog.user_id == t.id,
                                              TimeLog.date == today,
                                              TimeLog.session_end != None))
    return {"clocked_in": active is not None,
            "session_start": active.session_start.isoformat() if active else None,
            "today_minutes": today_mins}


# ═══════════════════════ COMMUNITY POSTS ═══════════════════════

class CommunityIn(BaseModel):
    channel: Optional[str] = "general"
    content: str


@router.get("/community")
def list_posts(channel: Optional[str] = None, db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(CommunityPost)
    if channel:
        q = q.filter(CommunityPost.channel == channel)
    return [{"id": p.id, "channel": p.channel, "author_type": p.author_type,
             "author_name": p.author_name, "content": p.content, "pinned": p.pinned,
             "created_at": p.created_at.isoformat() if p.created_at else None}
            for p in q.order_by(CommunityPost.pinned.desc(), CommunityPost.created_at.desc()).limit(100)]


@router.post("/community", status_code=201)
def create_post(d: CommunityIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    p = CommunityPost(channel=d.channel, author_type="admin", author_id=u.id,
                       author_name=u.full_name, content=d.content)
    db.add(p)
    db.commit()
    return {"id": p.id}


@router.put("/community/{i}/pin")
def toggle_pin(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    p = db.query(CommunityPost).filter(CommunityPost.id == i).first()
    if not p:
        raise HTTPException(404)
    p.pinned = not p.pinned
    db.commit()
    return {"ok": True, "pinned": p.pinned}


@router.delete("/community/{i}", status_code=204)
def del_post(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    p = db.query(CommunityPost).filter(CommunityPost.id == i).first()
    if not p:
        raise HTTPException(404)
    db.delete(p)
    db.commit()


# Talent can post to community
@router.get("/portal/talent/community")
def talent_community(channel: Optional[str] = None, t: Talent = Depends(_tauth),
                     db: Session = Depends(get_db)):
    q = db.query(CommunityPost)
    if channel:
        q = q.filter(CommunityPost.channel == channel)
    return [{"id": p.id, "channel": p.channel, "author_type": p.author_type,
             "author_name": p.author_name, "content": p.content, "pinned": p.pinned,
             "created_at": p.created_at.isoformat() if p.created_at else None}
            for p in q.order_by(CommunityPost.pinned.desc(), CommunityPost.created_at.desc()).limit(100)]


@router.post("/portal/talent/community", status_code=201)
async def talent_create_post(req: Request, t: Talent = Depends(_tauth),
                             db: Session = Depends(get_db)):
    body = await req.json()
    p = CommunityPost(channel=body.get("channel", "general"), author_type="talent",
                       author_id=t.id, author_name=t.full_name,
                       content=body.get("content", ""))
    db.add(p)
    db.commit()
    return {"id": p.id}


# ═══════════════════════ PORTAL UPDATES ═══════════════════════

class UpdateIn(BaseModel):
    target_type: str = "all"  # all, client, talent, staff
    target_id: Optional[int] = None
    title: str
    content: str
    priority: Optional[str] = "normal"


@router.get("/portal-updates")
def list_updates(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": up.id, "target_type": up.target_type, "target_id": up.target_id,
             "title": up.title, "content": up.content, "priority": up.priority,
             "created_at": up.created_at.isoformat() if up.created_at else None}
            for up in db.query(PortalUpdate).order_by(PortalUpdate.created_at.desc()).limit(100)]


@router.post("/portal-updates", status_code=201)
def create_update(d: UpdateIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    up = PortalUpdate(**d.model_dump())
    db.add(up)
    db.commit()
    return {"id": up.id}


@router.put("/portal-updates/{i}")
async def edit_update(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    up = db.query(PortalUpdate).filter(PortalUpdate.id == i).first()
    if not up:
        raise HTTPException(404)
    body = await req.json()
    for k, v in body.items():
        if hasattr(up, k) and k not in ("id", "created_at"):
            setattr(up, k, v)
    db.commit()
    return {"ok": True}


@router.delete("/portal-updates/{i}", status_code=204)
def del_update(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    up = db.query(PortalUpdate).filter(PortalUpdate.id == i).first()
    if not up:
        raise HTTPException(404)
    db.delete(up)
    db.commit()


# Portal-side: talent sees updates targeted at them
@router.get("/portal/talent/updates")
def talent_updates(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    updates = db.query(PortalUpdate).filter(
        (PortalUpdate.target_type == "all") |
        (PortalUpdate.target_type == "talent") |
        ((PortalUpdate.target_type == "talent") & (PortalUpdate.target_id == t.id))
    ).order_by(PortalUpdate.created_at.desc()).limit(20).all()
    return [{"id": up.id, "title": up.title, "content": up.content,
             "priority": up.priority,
             "created_at": up.created_at.isoformat() if up.created_at else None}
            for up in updates]


# Client sees updates targeted at them
@router.get("/portal/client/updates")
def client_updates(c: Client = Depends(_cauth), db: Session = Depends(get_db)):
    updates = db.query(PortalUpdate).filter(
        (PortalUpdate.target_type == "all") |
        (PortalUpdate.target_type == "client") |
        ((PortalUpdate.target_type == "client") & (PortalUpdate.target_id == c.id))
    ).order_by(PortalUpdate.created_at.desc()).limit(20).all()
    return [{"id": up.id, "title": up.title, "content": up.content,
             "priority": up.priority,
             "created_at": up.created_at.isoformat() if up.created_at else None}
            for up in updates]


# Staff sees updates targeted at them
@router.get("/portal/staff/updates")
def staff_updates(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    updates = db.query(PortalUpdate).filter(
        (PortalUpdate.target_type == "all") |
        (PortalUpdate.target_type == "staff") |
        ((PortalUpdate.target_type == "staff") & (PortalUpdate.target_id == s.id))
    ).order_by(PortalUpdate.created_at.desc()).limit(20).all()
    return [{"id": up.id, "title": up.title, "content": up.content,
             "priority": up.priority,
             "created_at": up.created_at.isoformat() if up.created_at else None}
            for up in updates]


# ═══════════════════════ ACTIVITY LOG ═══════════════════════

@router.get("/activity")
def list_activity(entity_type: Optional[str] = None, db: Session = Depends(get_db),
                  u: User = Depends(_auth)):
    q = db.query(ActivityLog)
    if entity_type:
        q = q.filter(ActivityLog.entity_type == entity_type)
    return [{"id": a.id, "actor_type": a.actor_type, "actor_name": a.actor_name,
             "action": a.action, "entity_type": a.entity_type, "entity_id": a.entity_id,
             "detail": a.detail,
             "created_at": a.created_at.isoformat() if a.created_at else None}
            for a in q.order_by(ActivityLog.created_at.desc()).limit(200)]


@router.post("/activity", status_code=201)
async def create_activity(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    _log(db, body.get("actor_type", "admin"), body.get("actor_name", u.full_name),
         body.get("action", ""), body.get("entity_type", ""),
         body.get("entity_id"), body.get("detail", ""))
    return {"ok": True}


# Simple helper to log activity from other routes
def _log(db, actor_type: str, actor_name: str, action: str,
         entity_type: str = "", entity_id: int = None, detail: str = ""):
    db.add(ActivityLog(actor_type=actor_type, actor_name=actor_name,
                        action=action, entity_type=entity_type,
                        entity_id=entity_id, detail=detail))
    try:
        db.commit()
    except Exception:
        db.rollback()


# ═══════════════════════ STORED FILES ═══════════════════════

@router.get("/files")
@router.get("/files")
def list_files(entity_type: Optional[str] = None, entity_id: Optional[int] = None,
               is_library: Optional[bool] = None, search: Optional[str] = None,
               db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(StoredFile)
    if entity_type:
        q = q.filter(StoredFile.entity_type == entity_type)
    if entity_id:
        q = q.filter(StoredFile.entity_id == entity_id)
    if is_library is not None:
        q = q.filter(StoredFile.is_library == is_library)
    if search:
        from sqlalchemy import or_
        s = f"%{search.lower()}%"
        q = q.filter(or_(
            StoredFile.filename.ilike(s),
            StoredFile.description.ilike(s),
            StoredFile.title.ilike(s),
        ))
    return [{"id": f.id, "filename": f.filename, "title": getattr(f, 'title', None) or f.filename,
             "file_type": f.file_type,
             "uploaded_by_name": f.uploaded_by_name, "entity_type": f.entity_type,
             "entity_id": f.entity_id,
             "is_library": bool(getattr(f, 'is_library', False)),
             "visible_to_talent_ids": getattr(f, 'visible_to_talent_ids', None) or [],
             "visible_to_staff_ids": getattr(f, 'visible_to_staff_ids', None) or [],
             "visible_to_client_ids": getattr(f, 'visible_to_client_ids', None) or [],
             "visible_to_all_talent": bool(getattr(f, 'visible_to_all_talent', False)),
             "visible_to_all_staff": bool(getattr(f, 'visible_to_all_staff', False)),
             "description": getattr(f, 'description', None),
             "tags": getattr(f, 'tags', None) or [],
             "file_size_bytes": getattr(f, 'file_size_bytes', 0) or 0,
             "download_count": getattr(f, 'download_count', 0) or 0,
             "created_at": f.created_at.isoformat() if f.created_at else None}
            for f in q.order_by(StoredFile.created_at.desc()).limit(500)]


@router.post("/files", status_code=201)
async def upload_file(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    file_data = body.get("file_data", "")
    # Calculate approximate byte size from base64
    size = int(len(file_data) * 3 / 4) if file_data else 0
    sf = StoredFile(
        filename=body.get("filename", "untitled"),
        title=body.get("title") or body.get("filename", "untitled"),
        file_type=body.get("file_type", "other"),
        file_data=file_data,
        file_size_bytes=size,
        uploaded_by_type="admin",
        uploaded_by_id=u.id,
        uploaded_by_name=u.full_name,
        entity_type=body.get("entity_type") or ("library" if body.get("is_library") else None),
        entity_id=body.get("entity_id"),
        is_library=bool(body.get("is_library", True)),  # default to library
        visible_to_talent_ids=body.get("visible_to_talent_ids") or [],
        visible_to_staff_ids=body.get("visible_to_staff_ids") or [],
        visible_to_client_ids=body.get("visible_to_client_ids") or [],
        visible_to_all_talent=bool(body.get("visible_to_all_talent", False)),
        visible_to_all_staff=bool(body.get("visible_to_all_staff", False)),
        description=body.get("description"),
        tags=body.get("tags") or [],
    )
    db.add(sf)
    db.commit()
    return {"id": sf.id, "filename": sf.filename}


@router.put("/files/{i}")
async def update_file(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    f = db.query(StoredFile).filter(StoredFile.id == i).first()
    if not f: raise HTTPException(404)
    body = await req.json()
    UPDATEABLE = {'filename', 'title', 'description', 'tags', 'is_library',
                  'visible_to_talent_ids', 'visible_to_staff_ids', 'visible_to_client_ids',
                  'visible_to_all_talent', 'visible_to_all_staff', 'entity_type', 'entity_id'}
    for k, v in body.items():
        if k in UPDATEABLE and hasattr(f, k):
            setattr(f, k, v)
    db.commit()
    return {"ok": True}


@router.get("/files/{i}")
def get_file_meta(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Metadata only, no file_data — fast list-click preview"""
    f = db.query(StoredFile).filter(StoredFile.id == i).first()
    if not f:
        raise HTTPException(404)
    return {"id": f.id, "filename": f.filename,
            "title": getattr(f, 'title', None) or f.filename,
            "file_type": f.file_type,
            "description": getattr(f, 'description', None),
            "tags": getattr(f, 'tags', None) or [],
            "uploaded_by_name": f.uploaded_by_name,
            "file_size_bytes": getattr(f, 'file_size_bytes', 0) or 0,
            "download_count": getattr(f, 'download_count', 0) or 0,
            "created_at": f.created_at.isoformat() if f.created_at else None}


@router.get("/files/{i}/download")
def download_file(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Returns base64 data for download or preview in the admin app"""
    from datetime import datetime
    f = db.query(StoredFile).filter(StoredFile.id == i).first()
    if not f:
        raise HTTPException(404)
    f.download_count = (f.download_count or 0) + 1
    f.last_accessed_at = datetime.utcnow()
    db.commit()
    return {"id": f.id, "filename": f.filename, "file_type": f.file_type,
            "file_data": f.file_data}


@router.delete("/files/{i}", status_code=204)
def del_file(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import Task, Ticket
    f = db.query(StoredFile).filter(StoredFile.id == i).first()
    if not f:
        raise HTTPException(404)
    # Remove this file's ID from any tasks/tickets that reference it
    for task in db.query(Task).filter(Task.attached_file_ids.isnot(None)).all():
        ids = task.attached_file_ids or []
        if i in ids:
            task.attached_file_ids = [x for x in ids if x != i]
    for ticket in db.query(Ticket).filter(Ticket.attached_file_ids.isnot(None)).all():
        ids = ticket.attached_file_ids or []
        if i in ids:
            ticket.attached_file_ids = [x for x in ids if x != i]
    db.delete(f)
    db.commit()


# ═══════════════════════ AI BRIEFINGS ═══════════════════════

@router.get("/briefings")
def list_briefings(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": b.id, "briefing_type": b.briefing_type, "content": b.content,
             "alerts": b.alerts or [], "opportunities": b.opportunities or [],
             "risks": b.risks or [], "world_intel": b.world_intel or [],
             "created_at": b.created_at.isoformat() if b.created_at else None}
            for b in db.query(AIBriefing).order_by(AIBriefing.created_at.desc()).limit(30)]


@router.post("/briefings", status_code=201)
async def create_briefing(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    b = AIBriefing(
        briefing_type=body.get("briefing_type", "daily"),
        content=body.get("content", ""),
        alerts=body.get("alerts", []),
        opportunities=body.get("opportunities", []),
        risks=body.get("risks", []),
        world_intel=body.get("world_intel", []),
    )
    db.add(b)
    db.commit()
    return {"id": b.id}


@router.delete("/briefings/{i}", status_code=204)
def del_briefing(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    b = db.query(AIBriefing).filter(AIBriefing.id == i).first()
    if not b:
        raise HTTPException(404)
    db.delete(b)
    db.commit()


# ═══════════════════════ FIELD WIRING ═══════════════════════
# Wire up: presence/last_seen_at on Talent/Staff, soft-delete on messages,
# clearance on threads, visible_to/attachments on SOPs, recovery_phrase on User,
# line_items on invoices, variables on simulations, location_region on entities

@router.post("/talent/{tid}/presence")
async def set_presence(tid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Talent).filter(Talent.id == tid).first()
    if not t:
        raise HTTPException(404)
    body = await req.json()
    t.presence = body.get("presence", "offline")
    t.last_seen_at = datetime.utcnow()
    db.commit()
    return {"ok": True, "presence": t.presence}


@router.post("/staff/{sid}/presence")
async def set_staff_presence(sid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    s = db.query(InternalStaff).filter(InternalStaff.id == sid).first()
    if not s:
        raise HTTPException(404)
    body = await req.json()
    s.presence = body.get("presence", "offline")
    s.last_seen_at = datetime.utcnow()
    db.commit()
    return {"ok": True, "presence": s.presence}


@router.post("/messages/{mid}/soft-delete")
def soft_delete_msg(mid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import Message
    m = db.query(Message).filter(Message.id == mid).first()
    if not m:
        raise HTTPException(404)
    m.deleted = True
    db.commit()
    return {"ok": True}


@router.post("/team-messages/{mid}/soft-delete")
def soft_delete_team_msg(mid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import TeamMessage
    m = db.query(TeamMessage).filter(TeamMessage.id == mid).first()
    if not m:
        raise HTTPException(404)
    m.deleted = True
    db.commit()
    return {"ok": True}


@router.post("/messages/threads/{tid}/clearance")
async def set_clearance(tid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import MessageThread
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread:
        raise HTTPException(404)
    body = await req.json()
    thread.clearance = body.get("clearance", "standard")
    db.commit()
    return {"ok": True, "clearance": thread.clearance}


@router.put("/sops/{sid}")
async def update_sop(sid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import SOP
    s = db.query(SOP).filter(SOP.id == sid).first()
    if not s:
        raise HTTPException(404)
    body = await req.json()
    for k, v in body.items():
        if hasattr(s, k) and k not in ("id", "created_at"):
            setattr(s, k, v)
    db.commit()
    return {"ok": True}


@router.post("/auth/recovery-phrase")
async def set_recovery(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    u.recovery_phrase = body.get("recovery_phrase", "")
    db.commit()
    return {"ok": True}
