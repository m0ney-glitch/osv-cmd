from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import Optional
from datetime import datetime
from pydantic import BaseModel
from ..database import get_db
from ..models import User, Ticket, TicketReply, Client
from ..utils import log_activity
from .deps import _auth, _tid

router = APIRouter(prefix="/tickets", tags=["tickets"])


class TicketIn(BaseModel):
    title: str; description: Optional[str] = None; ticket_type: Optional[str] = "external"
    client_id: Optional[int] = None; talent_id: Optional[int] = None; priority: Optional[str] = "medium"

class ReplyIn(BaseModel):
    message: str; author_name: Optional[str] = "Admin"; is_internal: Optional[bool] = False


@router.get("")
def list_tickets(status: Optional[str] = None, db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(Ticket)
    if status: q = q.filter(Ticket.status == status)
    return [_tid(t) for t in q.order_by(Ticket.created_at.desc())]


@router.post("", status_code=201)
def create_ticket(d: TicketIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    cnt = db.query(Ticket).count() + 1
    px = {"external": "EXT", "internal": "INT", "escalation": "ESC"}.get(d.ticket_type, "EXT")
    sla = {"critical": (60, 240), "high": (240, 1440), "medium": (1440, 4320), "low": (4320, 7200)}
    r, res = sla.get(d.priority, (1440, 4320))
    t = Ticket(
        **d.model_dump(),
        ref_code=f"OSV-{px}-{cnt:04d}",
        sla_response_minutes=r,
        sla_resolution_minutes=res,
        created_by_type="admin",
        created_by_id=u.id,
        created_by_name=u.full_name,
    )
    db.add(t); db.commit(); db.refresh(t)
    log_activity(db, "admin", u.full_name, "created_ticket", "ticket", t.id,
                 f"{t.ref_code}: {t.title} (priority: {t.priority})")
    # Telegram notification
    import asyncio
    from ..services.telegram import notify_ticket
    client_name = ""
    if t.client_id:
        c = db.query(Client).filter(Client.id == t.client_id).first()
        client_name = c.name if c else ""
    asyncio.create_task(notify_ticket(t.title, client_name, t.priority or "medium"))
    return _tid(t)


@router.get("/{i}")
def get_ticket(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Ticket).filter(Ticket.id == i).first()
    if not t: raise HTTPException(404)
    d = _tid(t)
    d["replies"] = [{"id": r.id, "author_type": r.author_type, "author_name": r.author_name,
                     "message": r.message, "is_internal": r.is_internal,
                     "created_at": r.created_at.isoformat() if r.created_at else None} for r in t.replies]
    return d


@router.post("/{i}/reply")
def reply_ticket(i: int, d: ReplyIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Ticket).filter(Ticket.id == i).first()
    if not t: raise HTTPException(404)
    db.add(TicketReply(ticket_id=i, author_type="admin", author_name=d.author_name, message=d.message, is_internal=d.is_internal))
    if not t.first_response_at: t.first_response_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


@router.put("/{i}")
async def update_ticket(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Ticket).filter(Ticket.id == i).first()
    if not t: raise HTTPException(404)
    prev_status = t.status
    body = await req.json()
    SKIP = {'id', 'ref_code', 'created_at', 'updated_at', 'created_by_type', 'created_by_id', 'created_by_name'}
    DATE_FIELDS = {'first_response_at', 'resolved_at'}
    for k, v in body.items():
        if k in SKIP or not hasattr(t, k):
            continue
        if k in DATE_FIELDS and isinstance(v, str):
            if not v.strip(): v = None
            else:
                try: v = datetime.fromisoformat(v.replace('Z', '+00:00'))
                except: continue
        setattr(t, k, v)
    # Track editor
    t.last_edited_by_type = "admin"
    t.last_edited_by_id = u.id
    t.last_edited_by_name = u.full_name
    t.last_edited_at = datetime.utcnow()
    db.commit()
    # Log status change specifically
    new_status = body.get("status")
    if new_status and new_status != prev_status:
        log_activity(db, "admin", u.full_name, f"ticket_status_{new_status}", "ticket", t.id,
                     f"{t.ref_code}: {prev_status} → {new_status}")
    else:
        log_activity(db, "admin", u.full_name, "edited_ticket", "ticket", t.id,
                     f"Updated: {t.ref_code}")
    return _tid(t)


@router.delete("/{i}", status_code=204)
def del_ticket(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Ticket).filter(Ticket.id == i).first()
    if not t: raise HTTPException(404)
    ref = t.ref_code
    db.delete(t); db.commit()
    log_activity(db, "admin", u.full_name, "deleted_ticket", "ticket", i, f"Deleted {ref}")


@router.post("/{i}/assign-sop")
async def assign_sop_to_ticket(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import SOP
    t = db.query(Ticket).filter(Ticket.id == i).first()
    if not t: raise HTTPException(404)
    body = await req.json()
    sop_id = body.get("sop_id")
    if sop_id:
        sop = db.query(SOP).filter(SOP.id == sop_id).first()
        if sop:
            t.sop_id = sop.id
            t.ticket_sop = sop.content
            db.commit()
            return {"ok": True, "message": f"SOP '{sop.title}' attached to ticket"}
    return {"ok": False, "message": "Provide sop_id"}


# ─── File attachments for tickets ───
@router.post("/{i}/attach-file")
async def attach_file_to_ticket(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Ticket).filter(Ticket.id == i).first()
    if not t: raise HTTPException(404)
    body = await req.json()
    file_id = body.get("file_id")
    if not file_id: raise HTTPException(400, "file_id required")
    current = list(t.attached_file_ids or [])
    if file_id not in current:
        current.append(file_id)
    t.attached_file_ids = current
    db.commit()
    return {"ok": True, "attached_file_ids": current}


@router.delete("/{i}/attach-file/{file_id}")
def detach_file_from_ticket(i: int, file_id: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Ticket).filter(Ticket.id == i).first()
    if not t: raise HTTPException(404)
    current = [fid for fid in (t.attached_file_ids or []) if fid != file_id]
    t.attached_file_ids = current
    db.commit()
    return {"ok": True}


@router.get("/{i}/files")
def get_ticket_files(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import StoredFile
    t = db.query(Ticket).filter(Ticket.id == i).first()
    if not t: raise HTTPException(404)
    file_ids = t.attached_file_ids or []
    files = db.query(StoredFile).filter(StoredFile.id.in_(file_ids)).all() if file_ids else []
    return [{"id": f.id, "filename": f.filename, "file_type": f.file_type,
             "uploaded_by_name": f.uploaded_by_name,
             "created_at": f.created_at.isoformat() if f.created_at else None} for f in files]
