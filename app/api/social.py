"""
Social features: talent-to-talent DMs, group chats, community comments, CHRO AI moderation.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_
from datetime import datetime
from ..database import get_db
from ..models import (User, Talent, InternalStaff, MessageThread, ThreadParticipant, Message,
                      GroupChat, GroupChatMember, GroupChatMessage, CommunityPost, CommunityComment)
from .deps import _auth, _tauth, _sauth

router = APIRouter(tags=["social"])


# ═══════════════════════ TALENT-TO-TALENT DMs ═══════════════════════

@router.get("/portal/talent/contacts")
def talent_contacts(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """List all active talent (excluding self) for DM"""
    others = db.query(Talent).filter(Talent.status == "active", Talent.id != t.id).all()
    return [{"id": x.id, "name": x.full_name, "role": x.role or "", "presence": x.presence or "offline"}
            for x in others]


@router.get("/portal/talent/dm-threads")
def talent_dm_threads(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """List all DM threads this talent is part of (talent-to-talent only)"""
    my_threads = db.query(ThreadParticipant).filter(
        ThreadParticipant.user_type == "talent",
        ThreadParticipant.user_id == t.id
    ).all()
    result = []
    for tp in my_threads:
        thread = tp.thread
        if not thread or thread.thread_type != "talent_dm":
            continue
        other = next((p for p in thread.participants
                      if not (p.user_type == "talent" and p.user_id == t.id)), None)
        last_msg = db.query(Message).filter(
            Message.thread_id == thread.id, Message.deleted == False
        ).order_by(Message.created_at.desc()).first()
        unread = 0
        if tp.last_read_at:
            unread = db.query(Message).filter(
                Message.thread_id == thread.id,
                Message.created_at > tp.last_read_at,
                Message.deleted == False
            ).count()
        elif last_msg:
            unread = db.query(Message).filter(
                Message.thread_id == thread.id, Message.deleted == False
            ).count()
        result.append({
            "thread_id": thread.id,
            "other_name": other.user_name if other else "Unknown",
            "other_id": other.user_id if other else 0,
            "last_message": last_msg.content[:80] if last_msg else "",
            "last_at": last_msg.created_at.isoformat() if last_msg and last_msg.created_at else None,
            "unread": unread,
        })
    result.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return result


@router.post("/portal/talent/dm-start")
async def talent_start_dm(req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """Start or find existing DM thread with another talent"""
    body = await req.json()
    other_id = body.get("talent_id")
    if not other_id or other_id == t.id:
        raise HTTPException(400, "Invalid recipient")
    other = db.query(Talent).filter(Talent.id == other_id).first()
    if not other:
        raise HTTPException(404, "Talent not found")
    # Check if DM thread already exists between these two
    my_threads = db.query(ThreadParticipant).filter(
        ThreadParticipant.user_type == "talent",
        ThreadParticipant.user_id == t.id
    ).all()
    for tp in my_threads:
        if tp.thread and tp.thread.thread_type == "talent_dm":
            if any(p.user_type == "talent" and p.user_id == other_id for p in tp.thread.participants):
                return {"thread_id": tp.thread_id}
    # Create new thread
    thread = MessageThread(thread_type="talent_dm")
    db.add(thread)
    db.flush()
    db.add(ThreadParticipant(thread_id=thread.id, user_type="talent", user_id=t.id, user_name=t.full_name))
    db.add(ThreadParticipant(thread_id=thread.id, user_type="talent", user_id=other_id, user_name=other.full_name))
    db.commit()
    return {"thread_id": thread.id}


@router.get("/portal/talent/dm/{thread_id}")
def talent_get_dm(thread_id: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """Get messages in a talent DM thread"""
    # Verify membership
    tp = db.query(ThreadParticipant).filter(
        ThreadParticipant.thread_id == thread_id,
        ThreadParticipant.user_type == "talent",
        ThreadParticipant.user_id == t.id
    ).first()
    if not tp:
        raise HTTPException(403, "Not a member of this thread")
    # Mark read
    tp.last_read_at = datetime.utcnow()
    db.commit()
    msgs = db.query(Message).filter(
        Message.thread_id == thread_id, Message.deleted == False
    ).order_by(Message.created_at.asc()).all()
    return [{"id": m.id, "sender_type": m.sender_type, "sender_id": m.sender_id,
             "sender_name": m.sender_name, "content": m.content,
             "ai_flagged": False,
             "created_at": m.created_at.isoformat() if m.created_at else None}
            for m in msgs]


@router.post("/portal/talent/dm/{thread_id}/send")
async def talent_send_dm(thread_id: int, req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    """Send a DM message"""
    body = await req.json()
    content = body.get("content", "").strip()
    if not content:
        raise HTTPException(400, "Empty message")
    # Verify membership
    tp = db.query(ThreadParticipant).filter(
        ThreadParticipant.thread_id == thread_id,
        ThreadParticipant.user_type == "talent",
        ThreadParticipant.user_id == t.id
    ).first()
    if not tp:
        raise HTTPException(403, "Not a member")
    msg = Message(thread_id=thread_id, sender_type="talent", sender_id=t.id,
                  sender_name=t.full_name, content=content)
    db.add(msg)
    tp.last_read_at = datetime.utcnow()
    db.commit()
    # AI moderation (async, non-blocking)
    import asyncio
    asyncio.create_task(_moderate_message(db, msg.id, content, t.full_name, "dm"))
    return {"ok": True, "id": msg.id}


# ═══════════════════════ GROUP CHATS ═══════════════════════

@router.get("/group-chats")
def list_groups(db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Admin: list all group chats"""
    groups = db.query(GroupChat).order_by(GroupChat.created_at.desc()).all()
    return [{"id": g.id, "name": g.name,
             "members": [{"id": m.id, "user_type": m.user_type, "user_id": m.user_id, "user_name": m.user_name}
                         for m in g.members],
             "message_count": len(g.messages),
             "created_at": g.created_at.isoformat() if g.created_at else None}
            for g in groups]


@router.post("/group-chats", status_code=201)
async def create_group(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Admin: create a group chat with members"""
    body = await req.json()
    name = body.get("name", "").strip()
    members = body.get("members", [])  # [{user_type, user_id, user_name}]
    if not name:
        raise HTTPException(400, "Name required")
    g = GroupChat(name=name)
    db.add(g)
    db.flush()
    # Add admin as member
    db.add(GroupChatMember(group_id=g.id, user_type="admin", user_id=u.id, user_name=u.full_name))
    for m in members:
        db.add(GroupChatMember(group_id=g.id, user_type=m["user_type"],
                               user_id=m["user_id"], user_name=m["user_name"]))
    db.commit()
    return {"id": g.id, "name": g.name}


@router.post("/group-chats/{gid}/members")
async def add_group_member(gid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    g = db.query(GroupChat).filter(GroupChat.id == gid).first()
    if not g:
        raise HTTPException(404)
    existing = db.query(GroupChatMember).filter(
        GroupChatMember.group_id == gid,
        GroupChatMember.user_type == body["user_type"],
        GroupChatMember.user_id == body["user_id"]
    ).first()
    if existing:
        raise HTTPException(400, "Already a member")
    db.add(GroupChatMember(group_id=gid, user_type=body["user_type"],
                           user_id=body["user_id"], user_name=body["user_name"]))
    db.commit()
    return {"ok": True}


@router.delete("/group-chats/{gid}/members/{mid}", status_code=204)
def rm_group_member(gid: int, mid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = db.query(GroupChatMember).filter(GroupChatMember.id == mid, GroupChatMember.group_id == gid).first()
    if m:
        db.delete(m)
        db.commit()


@router.delete("/group-chats/{gid}", status_code=204)
def delete_group(gid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    g = db.query(GroupChat).filter(GroupChat.id == gid).first()
    if g:
        db.delete(g)
        db.commit()


@router.get("/group-chats/{gid}/messages")
def group_messages(gid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import StoredFile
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
                "ai_flagged": m.ai_flagged, "ai_flag_reason": m.ai_flag_reason,
                "attachment": att,
                "edited": bool(getattr(m,'edited',False)),
                "edited_at": m.edited_at.isoformat() if getattr(m,'edited_at',None) else None,
                "created_at": m.created_at.isoformat() if m.created_at else None}
    return [ser(m) for m in msgs]


@router.post("/group-chats/{gid}/send")
async def group_send(gid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Admin send to group"""
    body = await req.json()
    content = body.get("content", "").strip()
    attached_file_id = body.get("attached_file_id")
    if not content and not attached_file_id:
        raise HTTPException(400, "Empty")
    msg = GroupChatMessage(group_id=gid, sender_type="admin", sender_id=u.id,
                           sender_name=u.full_name, content=content or "",
                           attached_file_id=attached_file_id)
    db.add(msg)
    db.commit()
    return {"ok": True, "id": msg.id}


@router.put("/group-chats/{gid}/messages/{mid}")
async def edit_group_msg(gid: int, mid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Admin can edit any message. Non-admins can only edit their own."""
    from datetime import datetime
    m = db.query(GroupChatMessage).filter(GroupChatMessage.id == mid, GroupChatMessage.group_id == gid).first()
    if not m:
        raise HTTPException(404)
    body = await req.json()
    m.content = body.get("content", m.content)
    m.edited = True
    m.edited_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


@router.put("/group-chats/{gid}")
async def rename_group(gid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Rename a group chat"""
    g = db.query(GroupChat).filter(GroupChat.id == gid).first()
    if not g:
        raise HTTPException(404)
    body = await req.json()
    if body.get("name"):
        g.name = body["name"]
    if "description" in body:
        g.description = body["description"]
    db.commit()
    return {"ok": True, "id": g.id, "name": g.name}


@router.delete("/group-chats/{gid}/messages/{mid}", status_code=204)
def delete_group_msg(gid: int, mid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = db.query(GroupChatMessage).filter(GroupChatMessage.id == mid, GroupChatMessage.group_id == gid).first()
    if m:
        m.deleted = True
        db.commit()


# Talent portal group chat access
@router.get("/portal/talent/group-chats")
def talent_groups(t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    memberships = db.query(GroupChatMember).filter(
        GroupChatMember.user_type == "talent", GroupChatMember.user_id == t.id
    ).all()
    result = []
    for m in memberships:
        g = m.group
        if not g:
            continue
        last = db.query(GroupChatMessage).filter(
            GroupChatMessage.group_id == g.id, GroupChatMessage.deleted == False
        ).order_by(GroupChatMessage.created_at.desc()).first()
        result.append({
            "id": g.id, "name": g.name,
            "member_count": len(g.members),
            "last_message": last.content[:80] if last else "",
            "last_at": last.created_at.isoformat() if last and last.created_at else None,
        })
    return result


@router.get("/portal/talent/group-chats/{gid}/messages")
def talent_group_messages(gid: int, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    # Verify membership
    mem = db.query(GroupChatMember).filter(
        GroupChatMember.group_id == gid,
        GroupChatMember.user_type == "talent",
        GroupChatMember.user_id == t.id
    ).first()
    if not mem:
        raise HTTPException(403, "Not a member")
    from ..models import StoredFile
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
                "ai_flagged": m.ai_flagged, "ai_flag_reason": m.ai_flag_reason,
                "attachment": att,
                "edited": bool(getattr(m,'edited',False)),
                "edited_at": m.edited_at.isoformat() if getattr(m,'edited_at',None) else None,
                "created_at": m.created_at.isoformat() if m.created_at else None}
    return [ser(m) for m in msgs]


@router.post("/portal/talent/group-chats/{gid}/send")
async def talent_group_send(gid: int, req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    body = await req.json()
    content = body.get("content", "").strip()
    attached_file_id = body.get("attached_file_id")
    if not content and not attached_file_id:
        raise HTTPException(400, "Empty")
    mem = db.query(GroupChatMember).filter(
        GroupChatMember.group_id == gid,
        GroupChatMember.user_type == "talent",
        GroupChatMember.user_id == t.id
    ).first()
    if not mem:
        raise HTTPException(403, "Not a member")
    msg = GroupChatMessage(group_id=gid, sender_type="talent", sender_id=t.id,
                           sender_name=t.full_name, content=content or "",
                           attached_file_id=attached_file_id)
    db.add(msg)
    db.commit()
    import asyncio
    asyncio.create_task(_moderate_group_msg(db, msg.id, content, t.full_name, gid))
    return {"ok": True, "id": msg.id}


# ═══════════════════════ COMMUNITY COMMENTS ═══════════════════════

@router.get("/community/{pid}/comments")
def list_comments(pid: int, db: Session = Depends(get_db)):
    comments = db.query(CommunityComment).filter(
        CommunityComment.post_id == pid
    ).order_by(CommunityComment.created_at.asc()).all()
    return [{"id": c.id, "author_type": c.author_type, "author_name": c.author_name,
             "content": c.content,
             "created_at": c.created_at.isoformat() if c.created_at else None}
            for c in comments]


@router.post("/community/{pid}/comments", status_code=201)
async def add_comment(pid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    post = db.query(CommunityPost).filter(CommunityPost.id == pid).first()
    if not post:
        raise HTTPException(404)
    c = CommunityComment(post_id=pid, author_type="admin", author_id=u.id,
                         author_name=u.full_name, content=body.get("content", ""))
    db.add(c)
    db.commit()
    return {"id": c.id}


@router.delete("/community/comments/{cid}", status_code=204)
def del_comment(cid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(CommunityComment).filter(CommunityComment.id == cid).first()
    if c:
        db.delete(c)
        db.commit()


# Talent portal comments
@router.post("/portal/talent/community/{pid}/comments", status_code=201)
async def talent_add_comment(pid: int, req: Request, t: Talent = Depends(_tauth), db: Session = Depends(get_db)):
    body = await req.json()
    post = db.query(CommunityPost).filter(CommunityPost.id == pid).first()
    if not post:
        raise HTTPException(404)
    c = CommunityComment(post_id=pid, author_type="talent", author_id=t.id,
                         author_name=t.full_name, content=body.get("content", ""))
    db.add(c)
    db.commit()
    return {"id": c.id}


# ═══════════════════════ AI CHRO MODERATION ═══════════════════════

async def _moderate_message(db_session, msg_id: int, content: str, sender: str, context: str):
    """CHRO AI scans messages and flags non-work content"""
    try:
        from ..services import call_ai, _pj, EXECUTIVES
        result = _pj(await call_ai(
            f"""You are the AI CHRO monitoring internal communications at Offshore Virtual.
Review this message and determine if it's work-appropriate.

Sender: {sender}
Context: {context}
Message: "{content}"

Return ONLY JSON: {{"appropriate": true/false, "reason": "brief reason if flagged"}}

Rules: Normal work chat, friendly banter, team coordination = appropriate.
Harassment, discrimination, explicit content, extended personal chat unrelated to work, 
sharing confidential info externally, complaints about management = flag it.
Be reasonable — casual friendly chat is fine. Only flag genuinely problematic content.""",
            system=EXECUTIVES.get("chro", {}).get("system", "You are an HR officer."),
            temp=0.2, max_tok=200
        ))
        if result and not result.get("appropriate", True):
            # Flag the message
            from ..models import Message, GroupChatMessage
            # Try DM message first
            m = db_session.query(Message).filter(Message.id == msg_id).first()
            if not m:
                return
            # We can't update the message model since it doesn't have ai_flagged
            # Instead send a notification
            from .telegram import notify_custom
            await notify_custom(
                "CHRO Alert",
                f"Flagged message from {sender}: {content[:100]}\nReason: {result.get('reason', 'N/A')}",
                "⚠️"
            )
    except Exception:
        pass


async def _moderate_group_msg(db_session, msg_id: int, content: str, sender: str, group_id: int):
    """CHRO AI scans group messages"""
    try:
        from ..services import call_ai, _pj, EXECUTIVES
        result = _pj(await call_ai(
            f"""You are the AI CHRO monitoring group chat at Offshore Virtual.
Review this message:

Sender: {sender}
Group chat ID: {group_id}
Message: "{content}"

Return ONLY JSON: {{"appropriate": true/false, "reason": "brief reason if flagged", "warning": "message to post in chat if flagged"}}

Rules: Work chat, coordination, friendly banter = fine. Flag harassment, discrimination, explicit content, 
extended non-work personal chat, confidential info sharing. Be reasonable.""",
            system=EXECUTIVES.get("chro", {}).get("system", "You are an HR officer."),
            temp=0.2, max_tok=300
        ))
        if result and not result.get("appropriate", True):
            from ..models import GroupChatMessage
            # Flag the message
            m = db_session.query(GroupChatMessage).filter(GroupChatMessage.id == msg_id).first()
            if m:
                m.ai_flagged = True
                m.ai_flag_reason = result.get("reason", "")
                db_session.commit()
            # Post CHRO warning in the group
            warning = result.get("warning", "Please keep conversations work-related.")
            bot_msg = GroupChatMessage(
                group_id=group_id, sender_type="ai", sender_id=0,
                sender_name="CHRO AI", content=f"⚠ {warning}"
            )
            db_session.add(bot_msg)
            db_session.commit()
            # Also notify admin via Telegram
            from ..services.telegram import notify_custom
            await notify_custom(
                "CHRO Alert — Group Chat",
                f"Flagged in group #{group_id}: {sender}: {content[:100]}\nReason: {result.get('reason', '')}",
            )
    except Exception:
        pass


# ═══════════════════════ ADMIN: VIEW ALL DMs ═══════════════════════

@router.get("/talent-dms")
def admin_talent_dms(db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Admin: see all talent-to-talent DM threads"""
    threads = db.query(MessageThread).filter(MessageThread.thread_type == "talent_dm").all()
    result = []
    for t in threads:
        names = [p.user_name for p in t.participants]
        msg_count = db.query(Message).filter(Message.thread_id == t.id, Message.deleted == False).count()
        last = db.query(Message).filter(
            Message.thread_id == t.id, Message.deleted == False
        ).order_by(Message.created_at.desc()).first()
        result.append({
            "thread_id": t.id,
            "participants": names,
            "message_count": msg_count,
            "last_message": last.content[:80] if last else "",
            "last_at": last.created_at.isoformat() if last and last.created_at else None,
        })
    result.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return result


@router.get("/talent-dms/{thread_id}")
def admin_read_talent_dm(thread_id: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Admin: read a talent DM thread"""
    msgs = db.query(Message).filter(
        Message.thread_id == thread_id, Message.deleted == False
    ).order_by(Message.created_at.asc()).all()
    return [{"id": m.id, "sender_type": m.sender_type, "sender_id": m.sender_id,
             "sender_name": m.sender_name, "content": m.content,
             "created_at": m.created_at.isoformat() if m.created_at else None}
            for m in msgs]
