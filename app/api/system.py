from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import Optional
from pydantic import BaseModel
from ..database import get_db
from ..models import User, WorkflowEntry, UndoLog, AuditLog
from .deps import _auth

router = APIRouter(tags=["system"])


class WFIn(BaseModel):
    entry_type: Optional[str] = "journal"; title: Optional[str] = None
    content: Optional[str] = None; tags: Optional[list] = []; pinned: Optional[bool] = False


@router.get("/workflow")
def list_wf(entry_type: Optional[str] = None, db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(WorkflowEntry)
    if entry_type: q = q.filter(WorkflowEntry.entry_type == entry_type)
    return [{"id": w.id, "entry_type": w.entry_type, "title": w.title, "content": w.content,
             "tags": w.tags or [], "pinned": w.pinned,
             "created_at": w.created_at.isoformat() if w.created_at else None}
            for w in q.order_by(WorkflowEntry.pinned.desc(), WorkflowEntry.created_at.desc())]


@router.post("/workflow", status_code=201)
def create_wf(d: WFIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    w = WorkflowEntry(**d.model_dump()); db.add(w); db.commit(); db.refresh(w)
    return {"id": w.id}


@router.put("/workflow/{i}")
async def update_wf(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    w = db.query(WorkflowEntry).filter(WorkflowEntry.id == i).first()
    if not w: raise HTTPException(404)
    body = await req.json()
    for k, v in body.items():
        if hasattr(w, k) and k not in ('id', 'created_at'): setattr(w, k, v)
    db.commit()
    return {"ok": True}


@router.delete("/workflow/{i}", status_code=204)
def del_wf(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    w = db.query(WorkflowEntry).filter(WorkflowEntry.id == i).first()
    if not w: raise HTTPException(404)
    db.add(UndoLog(entity_type="workflow", entity_data={"title": w.title, "content": w.content, "entry_type": w.entry_type}))
    db.delete(w); db.commit()


@router.get("/undo/last")
def get_last_undo(db: Session = Depends(get_db), u: User = Depends(_auth)):
    last = db.query(UndoLog).order_by(UndoLog.created_at.desc()).first()
    if not last: return {"available": False}
    return {"available": True, "id": last.id, "type": last.entity_type, "data": last.entity_data,
            "created_at": last.created_at.isoformat() if last.created_at else None}


@router.post("/undo/{uid}")
def do_undo(uid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    entry = db.query(UndoLog).filter(UndoLog.id == uid).first()
    if not entry: raise HTTPException(404)
    if entry.entity_type == "workflow":
        w = WorkflowEntry(title=entry.entity_data.get("title"), content=entry.entity_data.get("content"),
                          entry_type=entry.entity_data.get("entry_type", "journal"))
        db.add(w)
    db.delete(entry); db.commit()
    return {"ok": True}


@router.get("/audit")
def audit_log(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": a.id, "actor": a.actor, "action": a.action, "entity_type": a.entity_type,
             "details": a.details, "created_at": a.created_at.isoformat() if a.created_at else None}
            for a in db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(100)]
