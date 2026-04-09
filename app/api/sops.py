from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import Optional
from pydantic import BaseModel
from ..database import get_db
from ..models import User, SOP, Task
from ..services import gen_sop, call_ai
from .deps import _auth

router = APIRouter(prefix="/sops", tags=["sops"])


class SOPIn(BaseModel):
    title: str; category: Optional[str] = None; tags: Optional[list] = []; content: Optional[str] = None


@router.get("")
def list_sops(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": s.id, "title": s.title, "category": s.category, "tags": s.tags or [],
             "content": s.content, "version": s.version, "usage_count": s.usage_count or 0,
             "created_at": s.created_at.isoformat() if s.created_at else None}
            for s in db.query(SOP).order_by(SOP.created_at.desc())]


@router.post("", status_code=201)
def create_sop(d: SOPIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    s = SOP(**d.model_dump()); db.add(s); db.commit(); db.refresh(s)
    return {"id": s.id, "title": s.title}


@router.post("/generate")
async def ai_gen_sop(title: str, description: str = "", u: User = Depends(_auth)):
    return {"title": title, "content": await gen_sop(title, description)}


@router.delete("/{i}", status_code=204)
def del_sop(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    s = db.query(SOP).filter(SOP.id == i).first()
    if not s: raise HTTPException(404)
    db.delete(s); db.commit()


@router.post("/{sop_id}/assign")
async def assign_sop(sop_id: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    sop = db.query(SOP).filter(SOP.id == sop_id).first()
    if not sop: raise HTTPException(404, "SOP not found")
    task_id = body.get("task_id")
    if task_id:
        task = db.query(Task).filter(Task.id == task_id).first()
        if not task: raise HTTPException(404, "Task not found")
        task.sop_id = sop_id
        task.task_sop = sop.content
        db.commit()
        return {"ok": True, "message": f"SOP '{sop.title}' assigned to task '{task.title}'"}
    return {"ok": False, "message": "Provide task_id"}


@router.post("/ai-assign")
async def ai_assign_sop(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    task_id = body.get("task_id")
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task: raise HTTPException(404)
    content = await call_ai(
        f"Generate a detailed SOP for this task: '{task.title}'. Description: {task.description or 'N/A'}. Include step-by-step procedure, quality checks, and escalation path.",
        system="You are an operations expert. Generate clear, actionable SOPs.", temp=0.3, max_tok=2000)
    task.task_sop = content; db.commit()
    return {"ok": True, "task_id": task_id, "sop_content": content}
