from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_
from typing import Optional
from pydantic import BaseModel
from datetime import datetime
from ..database import get_db
from ..models import User, Talent, InternalStaff, MessageThread, ThreadParticipant, Message, Team, TeamMember, TeamMessage
from .deps import _auth, _tauth, _sauth

router = APIRouter(tags=["messaging"])


class NewThreadIn(BaseModel):
    recipient_type: str  # talent, staff, admin
    recipient_id: int
    message: str
    attached_file_id: Optional[int] = None

class MessageIn(BaseModel):
    content: str
    attached_file_id: Optional[int] = None

class TeamMsgIn(BaseModel):
    content: str
    attached_file_id: Optional[int] = None


def _attachment_info(file_id, db):
    """Return basic info about an attached file, or None"""
    if not file_id:
        return None
    from ..models import StoredFile
    f = db.query(StoredFile).filter(StoredFile.id == file_id).first()
    if not f:
        return None
    return {
        "id": f.id,
        "filename": f.filename,
        "title": getattr(f, 'title', None) or f.filename,
        "file_type": f.file_type,
        "file_size_bytes": getattr(f, 'file_size_bytes', 0) or 0,
    }


def _msg_to_dict(m, db):
    return {
        "id": m.id,
        "sender_type": m.sender_type,
        "sender_id": m.sender_id,
        "sender_name": m.sender_name,
        "content": m.content if not m.deleted else "[deleted]",
        "deleted": bool(m.deleted),
        "edited": bool(getattr(m, 'edited', False)),
        "edited_at": m.edited_at.isoformat() if getattr(m, 'edited_at', None) else None,
        "attachment": _attachment_info(getattr(m, 'attached_file_id', None), db),
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def _resolve_name(user_type, user_id, db):
    if user_type == "admin":
        u = db.query(User).filter(User.id == user_id).first()
        return u.full_name if u else "Admin"
    elif user_type == "talent":
        t = db.query(Talent).filter(Talent.id == user_id).first()
        return t.full_name if t else "Talent"
    elif user_type == "staff":
        s = db.query(InternalStaff).filter(InternalStaff.id == user_id).first()
        return s.full_name if s else "Staff"
    return "Unknown"


def _find_dm_thread(db, type1, id1, type2, id2):
    """Find existing DM thread between two people"""
    threads = db.query(MessageThread).filter(MessageThread.thread_type == "dm").all()
    for t in threads:
        parts = t.participants
        if len(parts) == 2:
            p_set = {(p.user_type, p.user_id) for p in parts}
            if (type1, id1) in p_set and (type2, id2) in p_set:
                return t
    return None


def _thread_dict(t, my_type, my_id, db):
    other = [p for p in t.participants if not (p.user_type == my_type and p.user_id == my_id)]
    other_name = other[0].user_name if other else "Unknown"
    last_msg = db.query(Message).filter(Message.thread_id == t.id).order_by(Message.created_at.desc()).first()
    my_part = next((p for p in t.participants if p.user_type == my_type and p.user_id == my_id), None)
    unread = 0
    if my_part and my_part.last_read_at:
        unread = db.query(Message).filter(Message.thread_id == t.id, Message.created_at > my_part.last_read_at).count()
    elif my_part:
        unread = db.query(Message).filter(Message.thread_id == t.id).count()
    return {
        "id": t.id, "type": t.thread_type, "title": t.title or other_name,
        "other_name": other_name, "unread": unread,
        "last_message": last_msg.content[:80] if last_msg else None,
        "last_at": last_msg.created_at.isoformat() if last_msg else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


# ─── Admin messaging ───
@router.get("/messages/threads")
def list_threads(db: Session = Depends(get_db), u: User = Depends(_auth)):
    parts = db.query(ThreadParticipant).filter(ThreadParticipant.user_type == "admin", ThreadParticipant.user_id == u.id).all()
    threads = [_thread_dict(db.query(MessageThread).get(p.thread_id), "admin", u.id, db)
               for p in parts if db.query(MessageThread).get(p.thread_id)]
    threads.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return threads


@router.post("/messages/threads")
def create_thread(d: NewThreadIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    # Check for existing DM
    existing = _find_dm_thread(db, "admin", u.id, d.recipient_type, d.recipient_id)
    if existing:
        # Just add message to existing thread
        msg = Message(thread_id=existing.id, sender_type="admin", sender_id=u.id, sender_name=u.full_name, content=d.message, attached_file_id=d.attached_file_id)
        db.add(msg); existing.updated_at = datetime.utcnow(); db.commit()
        return {"thread_id": existing.id, "created": False}

    rec_name = _resolve_name(d.recipient_type, d.recipient_id, db)
    thread = MessageThread(thread_type="dm")
    db.add(thread); db.flush()
    db.add(ThreadParticipant(thread_id=thread.id, user_type="admin", user_id=u.id, user_name=u.full_name))
    db.add(ThreadParticipant(thread_id=thread.id, user_type=d.recipient_type, user_id=d.recipient_id, user_name=rec_name))
    db.add(Message(thread_id=thread.id, sender_type="admin", sender_id=u.id, sender_name=u.full_name, content=d.message, attached_file_id=d.attached_file_id))
    db.commit()
    return {"thread_id": thread.id, "created": True}


@router.get("/messages/threads/{tid}")
def get_thread(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread: raise HTTPException(404)
    # Mark as read
    part = next((p for p in thread.participants if p.user_type == "admin" and p.user_id == u.id), None)
    if part: part.last_read_at = datetime.utcnow(); db.commit()
    msgs = [_msg_to_dict(m, db) for m in db.query(Message).filter(Message.thread_id == tid).order_by(Message.created_at.asc())]
    return {"id": thread.id, "messages": msgs, "participants": [
        {"user_type": p.user_type, "user_id": p.user_id, "user_name": p.user_name} for p in thread.participants]}


@router.post("/messages/threads/{tid}/send")
def send_message(tid: int, d: MessageIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread: raise HTTPException(404)
    msg = Message(thread_id=tid, sender_type="admin", sender_id=u.id, sender_name=u.full_name, content=d.content, attached_file_id=d.attached_file_id)
    db.add(msg); thread.updated_at = datetime.utcnow(); db.commit()
    return {"ok": True, "id": msg.id}


@router.get("/messages/contacts")
def list_contacts(db: Session = Depends(get_db), u: User = Depends(_auth)):
    """List all people the admin can message"""
    talent = [{"type": "talent", "id": t.id, "name": t.full_name, "role": t.role, "login_id": t.login_id}
              for t in db.query(Talent).filter(Talent.status == "active").order_by(Talent.full_name)]
    staff = [{"type": "staff", "id": s.id, "name": s.full_name, "role": s.role, "login_id": s.login_id}
             for s in db.query(InternalStaff).filter(InternalStaff.status == "active").order_by(InternalStaff.full_name)]
    return {"talent": talent, "staff": staff}


# ─── Talent messaging (portal) ───
@router.get("/portal/talent/messages/threads")
def talent_threads(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    parts = db.query(ThreadParticipant).filter(ThreadParticipant.user_type == "talent", ThreadParticipant.user_id == t.id).all()
    threads = [_thread_dict(db.query(MessageThread).get(p.thread_id), "talent", t.id, db)
               for p in parts if db.query(MessageThread).get(p.thread_id)]
    threads.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return threads


@router.get("/portal/talent/messages/threads/{tid}")
def talent_get_thread(tid: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread: raise HTTPException(404)
    # Verify participant
    if not any(p.user_type == "talent" and p.user_id == t.id for p in thread.participants):
        raise HTTPException(403)
    part = next((p for p in thread.participants if p.user_type == "talent" and p.user_id == t.id), None)
    if part: part.last_read_at = datetime.utcnow(); db.commit()
    msgs = [_msg_to_dict(m, db) for m in db.query(Message).filter(Message.thread_id == tid).order_by(Message.created_at.asc())]
    return {"id": thread.id, "messages": msgs}


@router.post("/portal/talent/messages/threads/{tid}/send")
def talent_send(tid: int, d: MessageIn, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread: raise HTTPException(404)
    if not any(p.user_type == "talent" and p.user_id == t.id for p in thread.participants):
        raise HTTPException(403)
    msg = Message(thread_id=tid, sender_type="talent", sender_id=t.id, sender_name=t.full_name, content=d.content, attached_file_id=d.attached_file_id)
    db.add(msg); thread.updated_at = datetime.utcnow(); db.commit()
    return {"ok": True}


@router.post("/portal/talent/messages/new")
async def talent_new_thread(req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    body = await req.json()
    rec_type = body.get("recipient_type", "admin")
    rec_id = body.get("recipient_id", 1)
    message = body.get("message", "")
    existing = _find_dm_thread(db, "talent", t.id, rec_type, rec_id)
    if existing:
        msg = Message(thread_id=existing.id, sender_type="talent", sender_id=t.id, sender_name=t.full_name, content=message)
        db.add(msg); existing.updated_at = datetime.utcnow(); db.commit()
        return {"thread_id": existing.id}
    rec_name = _resolve_name(rec_type, rec_id, db)
    thread = MessageThread(thread_type="dm"); db.add(thread); db.flush()
    db.add(ThreadParticipant(thread_id=thread.id, user_type="talent", user_id=t.id, user_name=t.full_name))
    db.add(ThreadParticipant(thread_id=thread.id, user_type=rec_type, user_id=rec_id, user_name=rec_name))
    db.add(Message(thread_id=thread.id, sender_type="talent", sender_id=t.id, sender_name=t.full_name, content=message))
    db.commit()
    return {"thread_id": thread.id}


# ─── Staff messaging (portal) ───
@router.get("/portal/staff/messages/threads")
def staff_threads(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    parts = db.query(ThreadParticipant).filter(ThreadParticipant.user_type == "staff", ThreadParticipant.user_id == s.id).all()
    threads = [_thread_dict(db.query(MessageThread).get(p.thread_id), "staff", s.id, db)
               for p in parts if db.query(MessageThread).get(p.thread_id)]
    threads.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return threads


@router.get("/portal/staff/messages/threads/{tid}")
def staff_get_thread(tid: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread: raise HTTPException(404)
    if not any(p.user_type == "staff" and p.user_id == s.id for p in thread.participants):
        raise HTTPException(403)
    part = next((p for p in thread.participants if p.user_type == "staff" and p.user_id == s.id), None)
    if part: part.last_read_at = datetime.utcnow(); db.commit()
    msgs = [_msg_to_dict(m, db) for m in db.query(Message).filter(Message.thread_id == tid).order_by(Message.created_at.asc())]
    return {"id": thread.id, "messages": msgs}


@router.post("/portal/staff/messages/threads/{tid}/send")
def staff_send(tid: int, d: MessageIn, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread: raise HTTPException(404)
    msg = Message(thread_id=tid, sender_type="staff", sender_id=s.id, sender_name=s.full_name, content=d.content, attached_file_id=d.attached_file_id)
    db.add(msg); thread.updated_at = datetime.utcnow(); db.commit()
    return {"ok": True}


# ─── Team group discussions ───
@router.get("/teams/{tid}/messages")
def team_messages(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    msgs = db.query(TeamMessage).filter(TeamMessage.team_id == tid).order_by(TeamMessage.created_at.asc()).all()
    return [{"id": m.id, "sender_type": m.sender_type, "sender_name": m.sender_name, "content": m.content,
             "created_at": m.created_at.isoformat() if m.created_at else None} for m in msgs]


@router.post("/teams/{tid}/messages")
def send_team_msg(tid: int, d: TeamMsgIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    msg = TeamMessage(team_id=tid, sender_type="admin", sender_id=u.id, sender_name=u.full_name, content=d.content)
    db.add(msg); db.commit()
    return {"ok": True}


@router.get("/portal/talent/teams/{tid}/messages")
def talent_team_msgs(tid: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    # Verify member
    member = db.query(TeamMember).filter(TeamMember.team_id == tid, TeamMember.talent_id == t.id).first()
    if not member: raise HTTPException(403, "Not a team member")
    msgs = db.query(TeamMessage).filter(TeamMessage.team_id == tid).order_by(TeamMessage.created_at.asc()).all()
    return [{"id": m.id, "sender_type": m.sender_type, "sender_name": m.sender_name, "content": m.content,
             "created_at": m.created_at.isoformat() if m.created_at else None} for m in msgs]


@router.post("/portal/talent/teams/{tid}/messages")
async def talent_send_team_msg(tid: int, req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    member = db.query(TeamMember).filter(TeamMember.team_id == tid, TeamMember.talent_id == t.id).first()
    if not member: raise HTTPException(403, "Not a team member")
    body = await req.json()
    msg = TeamMessage(team_id=tid, sender_type="talent", sender_id=t.id, sender_name=t.full_name, content=body.get("content", ""))
    db.add(msg); db.commit()
    return {"ok": True}


# ─── Talent contacts list (for talent-to-talent DMs) ───
@router.get("/portal/talent/contacts")
def talent_contacts(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """List all other active talent for DM"""
    others = db.query(Talent).filter(Talent.status == "active", Talent.id != t.id).all()
    return [{"id": o.id, "type": "talent", "name": o.full_name, "role": o.role or "",
             "avatar": o.avatar_initials or o.full_name[0] if o.full_name else "?",
             "photo": o.profile_photo[:100] + "..." if o.profile_photo and len(o.profile_photo) > 100 else o.profile_photo,
             "presence": o.presence or "offline"}
            for o in others]


# ─── Talent-to-talent DM start ───
@router.post("/portal/talent/dm-start")
async def talent_dm_start(req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    body = await req.json()
    target_id = body.get("talent_id")
    if not target_id:
        raise HTTPException(400, "talent_id required")
    target = db.query(Talent).filter(Talent.id == target_id).first()
    if not target:
        raise HTTPException(404, "Talent not found")
    # Check if DM thread already exists
    existing = _find_dm_thread(db, "talent", t.id, "talent", target_id)
    if existing:
        return {"thread_id": existing.id}
    # Create new thread
    thread = MessageThread(thread_type="dm"); db.add(thread); db.flush()
    db.add(ThreadParticipant(thread_id=thread.id, user_type="talent", user_id=t.id, user_name=t.full_name))
    db.add(ThreadParticipant(thread_id=thread.id, user_type="talent", user_id=target_id, user_name=target.full_name))
    db.commit()
    return {"thread_id": thread.id}


# ─── Talent peer DM list ───
@router.get("/portal/talent/dm-threads")
def talent_peer_threads(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """Get all DM threads where this talent is a participant AND the other party is also talent"""
    parts = db.query(ThreadParticipant).filter(
        ThreadParticipant.user_type == "talent", ThreadParticipant.user_id == t.id).all()
    threads = []
    for p in parts:
        thread = db.query(MessageThread).get(p.thread_id)
        if not thread:
            continue
        # Check if the other participant is talent (not admin)
        other = next((pp for pp in thread.participants
                      if not (pp.user_type == "talent" and pp.user_id == t.id)), None)
        if other and other.user_type == "talent":
            threads.append(_thread_dict(thread, "talent", t.id, db))
    threads.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return threads


# ─── Talent peer DM send ───
@router.post("/portal/talent/dm/{tid}/send")
async def talent_peer_send(tid: int, d: MessageIn, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread:
        raise HTTPException(404)
    if not any(p.user_type == "talent" and p.user_id == t.id for p in thread.participants):
        raise HTTPException(403)
    msg = Message(thread_id=tid, sender_type="talent", sender_id=t.id, sender_name=t.full_name, content=d.content, attached_file_id=d.attached_file_id)
    db.add(msg); thread.updated_at = datetime.utcnow(); db.commit()
    # Telegram notify (fire and forget, don't let failures break the request)
    try:
        import asyncio
        from ..services.telegram import notify_message
        asyncio.create_task(notify_message(t.full_name, d.content[:100]))
    except Exception:
        pass
    return {"ok": True}


# ─── Talent peer DM read ───
@router.get("/portal/talent/dm/{tid}")
def talent_peer_read(tid: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread:
        raise HTTPException(404)
    if not any(p.user_type == "talent" and p.user_id == t.id for p in thread.participants):
        raise HTTPException(403)
    part = next((p for p in thread.participants if p.user_type == "talent" and p.user_id == t.id), None)
    if part:
        part.last_read_at = datetime.utcnow(); db.commit()
    msgs = [_msg_to_dict(m, db) for m in db.query(Message).filter(Message.thread_id == tid).order_by(Message.created_at.asc())]
    return {"id": thread.id, "messages": msgs}


# ─── Talent profile photo upload ───
@router.post("/portal/talent/profile/photo")
async def talent_upload_photo(req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    body = await req.json()
    photo = body.get("photo", "")  # base64 string
    if not photo:
        raise HTTPException(400, "No photo data")
    if len(photo) > 2_000_000:  # ~1.5MB image
        raise HTTPException(400, "Image too large (max 1.5MB)")
    t.profile_photo = photo
    db.commit()
    return {"ok": True}


@router.get("/portal/talent/profile")
def talent_profile(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    return {"id": t.id, "full_name": t.full_name, "email": t.email, "role": t.role,
            "bio": t.bio, "phone": t.phone, "location_country": t.location_country,
            "profile_photo": t.profile_photo, "avatar_initials": t.avatar_initials}


@router.put("/portal/talent/profile")
async def talent_update_profile(req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    body = await req.json()
    for k in ["bio", "phone", "avatar_initials"]:
        if k in body:
            setattr(t, k, body[k])
    db.commit()
    return {"ok": True}


# ─── Message management: pin, delete, save ───
@router.post("/messages/{mid}/pin")
def pin_message(mid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = db.query(Message).filter(Message.id == mid).first()
    if not m: raise HTTPException(404)
    m.pinned = not m.pinned; db.commit()
    return {"ok": True, "pinned": m.pinned}


@router.delete("/messages/{mid}")
def delete_message(mid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = db.query(Message).filter(Message.id == mid).first()
    if not m: raise HTTPException(404)
    m.deleted = True; db.commit()
    return {"ok": True}


@router.get("/messages/threads/{tid}/pinned")
def pinned_messages(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    msgs = db.query(Message).filter(Message.thread_id == tid, Message.pinned == True, Message.deleted == False).all()
    return [_msg_to_dict(m, db) for m in msgs]


@router.delete("/messages/threads/{tid}")
def delete_thread(tid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    thread = db.query(MessageThread).filter(MessageThread.id == tid).first()
    if not thread: raise HTTPException(404)
    db.delete(thread); db.commit()
    return {"ok": True}


# ─── Staff portal: DM with talent or other staff ───
@router.get("/portal/staff/dm-contacts")
def staff_dm_contacts(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    talent = [{"type": "talent", "id": t.id, "name": t.full_name, "role": t.role or "", "presence": t.presence or "offline"}
              for t in db.query(Talent).filter(Talent.status == "active")]
    staff = [{"type": "staff", "id": x.id, "name": x.full_name, "role": x.role or "", "presence": x.presence or "offline"}
             for x in db.query(InternalStaff).filter(InternalStaff.status == "active", InternalStaff.id != s.id)]
    return {"talent": talent, "staff": staff}


@router.get("/portal/staff/dm-threads")
def staff_dm_threads(s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    parts = db.query(ThreadParticipant).filter(
        ThreadParticipant.user_type == "staff", ThreadParticipant.user_id == s.id).all()
    result = []
    for p in parts:
        thread = db.query(MessageThread).get(p.thread_id)
        if not thread or thread.thread_type not in ("dm", "staff_dm"):
            continue
        other = next((pp for pp in thread.participants
                      if not (pp.user_type == "staff" and pp.user_id == s.id)), None)
        if not other:
            continue
        last_msg = db.query(Message).filter(
            Message.thread_id == thread.id, Message.deleted == False
        ).order_by(Message.created_at.desc()).first()
        unread = 0
        if p.last_read_at:
            unread = db.query(Message).filter(
                Message.thread_id == thread.id, Message.created_at > p.last_read_at, Message.deleted == False).count()
        result.append({
            "thread_id": thread.id, "other_name": other.user_name,
            "other_type": other.user_type, "other_id": other.user_id,
            "last_message": last_msg.content[:80] if last_msg else "",
            "last_at": last_msg.created_at.isoformat() if last_msg and last_msg.created_at else None,
            "unread": unread,
        })
    result.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return result


@router.post("/portal/staff/dm-start")
async def staff_start_dm(req: Request, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    body = await req.json()
    target_type = body.get("type", "talent")
    target_id = body.get("id")
    if not target_id:
        raise HTTPException(400, "id required")
    # Resolve name
    if target_type == "talent":
        target = db.query(Talent).filter(Talent.id == target_id).first()
    else:
        target = db.query(InternalStaff).filter(InternalStaff.id == target_id).first()
    if not target:
        raise HTTPException(404)
    target_name = target.full_name
    # Check existing thread
    my_threads = db.query(ThreadParticipant).filter(
        ThreadParticipant.user_type == "staff", ThreadParticipant.user_id == s.id).all()
    for tp in my_threads:
        t = tp.thread
        if not t:
            continue
        if any(p.user_type == target_type and p.user_id == target_id for p in t.participants):
            return {"thread_id": t.id}
    # Create new
    thread = MessageThread(thread_type="staff_dm")
    db.add(thread); db.flush()
    db.add(ThreadParticipant(thread_id=thread.id, user_type="staff", user_id=s.id, user_name=s.full_name))
    db.add(ThreadParticipant(thread_id=thread.id, user_type=target_type, user_id=target_id, user_name=target_name))
    db.commit()
    return {"thread_id": thread.id}


@router.get("/portal/staff/dm/{tid}")
def staff_read_dm(tid: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    tp = db.query(ThreadParticipant).filter(
        ThreadParticipant.thread_id == tid, ThreadParticipant.user_type == "staff",
        ThreadParticipant.user_id == s.id).first()
    if not tp:
        raise HTTPException(403)
    from datetime import datetime
    tp.last_read_at = datetime.utcnow(); db.commit()
    msgs = db.query(Message).filter(
        Message.thread_id == tid, Message.deleted == False
    ).order_by(Message.created_at.asc()).all()
    return [_msg_to_dict(m, db) for m in msgs]


@router.post("/portal/staff/dm/{tid}/send")
async def staff_send_dm(tid: int, req: Request, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    body = await req.json()
    content = body.get("content", "").strip()
    attached_file_id = body.get("attached_file_id")
    if not content and not attached_file_id:
        raise HTTPException(400)
    tp = db.query(ThreadParticipant).filter(
        ThreadParticipant.thread_id == tid, ThreadParticipant.user_type == "staff",
        ThreadParticipant.user_id == s.id).first()
    if not tp:
        raise HTTPException(403)
    from datetime import datetime
    msg = Message(thread_id=tid, sender_type="staff", sender_id=s.id,
                  sender_name=s.full_name, content=content or "", attached_file_id=attached_file_id)
    db.add(msg); tp.last_read_at = datetime.utcnow(); db.commit()
    return {"ok": True, "id": msg.id}


# ═══════════════ Message edit/delete (DM messages) ═══════════════
class MessageEditIn(BaseModel):
    content: str


def _can_edit_message(m, user_type, user_id):
    """Check if user can edit this message"""
    if user_type == "admin":
        return True  # Admin can edit any
    return m.sender_type == user_type and m.sender_id == user_id


@router.put("/messages/{mid}")
def admin_edit_message(mid: int, d: MessageEditIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = db.query(Message).filter(Message.id == mid).first()
    if not m: raise HTTPException(404)
    m.content = d.content
    m.edited = True
    m.edited_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


@router.delete("/messages/{mid}", status_code=204)
def admin_delete_message(mid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = db.query(Message).filter(Message.id == mid).first()
    if not m: raise HTTPException(404)
    m.deleted = True
    db.commit()


@router.put("/portal/talent/messages/{mid}")
def talent_edit_message(mid: int, d: MessageEditIn, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    m = db.query(Message).filter(Message.id == mid).first()
    if not m: raise HTTPException(404)
    if not (m.sender_type == "talent" and m.sender_id == t.id):
        raise HTTPException(403, "Can only edit your own messages")
    m.content = d.content
    m.edited = True
    m.edited_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


@router.delete("/portal/talent/messages/{mid}", status_code=204)
def talent_delete_message(mid: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    m = db.query(Message).filter(Message.id == mid).first()
    if not m: raise HTTPException(404)
    if not (m.sender_type == "talent" and m.sender_id == t.id):
        raise HTTPException(403)
    m.deleted = True
    db.commit()


@router.put("/portal/staff/messages/{mid}")
def staff_edit_message(mid: int, d: MessageEditIn, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    m = db.query(Message).filter(Message.id == mid).first()
    if not m: raise HTTPException(404)
    if not (m.sender_type == "staff" and m.sender_id == s.id):
        raise HTTPException(403)
    m.content = d.content
    m.edited = True
    m.edited_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


@router.delete("/portal/staff/messages/{mid}", status_code=204)
def staff_delete_message(mid: int, s: InternalStaff = Depends(_sauth), db: Session = Depends(get_db)):
    m = db.query(Message).filter(Message.id == mid).first()
    if not m: raise HTTPException(404)
    if not (m.sender_type == "staff" and m.sender_id == s.id):
        raise HTTPException(403)
    m.deleted = True
    db.commit()
