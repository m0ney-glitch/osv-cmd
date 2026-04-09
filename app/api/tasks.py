from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import Optional
from datetime import datetime
from pydantic import BaseModel
from ..database import get_db
from ..models import User, Task, TaskAssignee, TaskComment, Talent
from ..utils import log_activity
from .deps import _auth, _tkd

router = APIRouter(prefix="/tasks", tags=["tasks"])


class TaskIn(BaseModel):
    title: str; description: Optional[str] = None; client_id: Optional[int] = None
    talent_id: Optional[int] = None; priority: Optional[str] = "medium"
    status: Optional[str] = "pending"; due_date: Optional[str] = None
    collaborator_ids: Optional[list] = []


@router.get("")
def list_tasks(status: Optional[str] = None, db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(Task)
    if status and status != "all": q = q.filter(Task.status == status)
    return [_tkd(t, db) for t in q.order_by(Task.created_at.desc())]


@router.post("", status_code=201)
def create_task(d: TaskIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    dd = d.model_dump(exclude={"collaborator_ids"})
    if dd.get("due_date"):
        try: dd["due_date"] = datetime.fromisoformat(dd["due_date"])
        except: dd["due_date"] = None
    t = Task(
        **dd,
        created_by_type="admin",
        created_by_id=u.id,
        created_by_name=u.full_name,
    )
    db.add(t); db.flush()
    # Add collaborators
    for cid in (d.collaborator_ids or []):
        if cid != d.talent_id:
            db.add(TaskAssignee(task_id=t.id, talent_id=cid, role="collaborator"))
    if d.talent_id:
        db.add(TaskAssignee(task_id=t.id, talent_id=d.talent_id, role="lead"))
    db.commit(); db.refresh(t)
    log_activity(db, "admin", u.full_name, "created_task", "task", t.id,
                 f"Created task: {t.title}")
    return _tkd(t, db)


@router.put("/{i}")
def update_task(i: int, d: TaskIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Task).filter(Task.id == i).first()
    if not t: raise HTTPException(404)
    prev_status = t.status
    for k, v in d.model_dump(exclude_unset=True, exclude={"collaborator_ids"}).items():
        if k == "due_date" and v:
            try: v = datetime.fromisoformat(v)
            except: continue
        setattr(t, k, v)
    if d.status == "completed" and not t.completed_at:
        t.completed_at = datetime.utcnow()
    # Track editor
    t.last_edited_by_type = "admin"
    t.last_edited_by_id = u.id
    t.last_edited_by_name = u.full_name
    t.last_edited_at = datetime.utcnow()
    db.commit(); db.refresh(t)
    # Log significant changes
    if d.status and d.status != prev_status:
        log_activity(db, "admin", u.full_name, f"task_status_{d.status}", "task", t.id,
                     f"{t.title}: {prev_status} → {d.status}")
    else:
        log_activity(db, "admin", u.full_name, "edited_task", "task", t.id,
                     f"Updated: {t.title}")
    return _tkd(t, db)


# ─── File attachments ───
@router.post("/{i}/attach-file")
async def attach_file_to_task(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Task).filter(Task.id == i).first()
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
def detach_file_from_task(i: int, file_id: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Task).filter(Task.id == i).first()
    if not t: raise HTTPException(404)
    current = [fid for fid in (t.attached_file_ids or []) if fid != file_id]
    t.attached_file_ids = current
    db.commit()
    return {"ok": True}


@router.get("/{i}/files")
def get_task_files(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import StoredFile
    t = db.query(Task).filter(Task.id == i).first()
    if not t: raise HTTPException(404)
    file_ids = t.attached_file_ids or []
    files = db.query(StoredFile).filter(StoredFile.id.in_(file_ids)).all() if file_ids else []
    return [{"id": f.id, "filename": f.filename, "file_type": f.file_type,
             "uploaded_by_name": f.uploaded_by_name,
             "created_at": f.created_at.isoformat() if f.created_at else None} for f in files]


@router.delete("/{i}", status_code=204)
def del_task(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Task).filter(Task.id == i).first()
    if not t: raise HTTPException(404)
    db.delete(t); db.commit()


# ─── Task Collaboration ───
@router.post("/{i}/collaborators")
async def add_collaborator(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Task).filter(Task.id == i).first()
    if not t: raise HTTPException(404)
    body = await req.json()
    tid = body.get("talent_id")
    role = body.get("role", "collaborator")
    existing = db.query(TaskAssignee).filter(TaskAssignee.task_id == i, TaskAssignee.talent_id == tid).first()
    if existing: return {"ok": True, "msg": "Already assigned"}
    db.add(TaskAssignee(task_id=i, talent_id=tid, role=role)); db.commit()
    return {"ok": True}


@router.delete("/{i}/collaborators/{aid}")
def remove_collaborator(i: int, aid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    a = db.query(TaskAssignee).filter(TaskAssignee.id == aid, TaskAssignee.task_id == i).first()
    if not a: raise HTTPException(404)
    db.delete(a); db.commit()
    return {"ok": True}


# ─── Task Comments / Discussion ───
@router.get("/{i}/comments")
def task_comments(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": c.id, "author_type": c.author_type, "author_name": c.author_name,
             "content": c.content, "created_at": c.created_at.isoformat() if c.created_at else None}
            for c in db.query(TaskComment).filter(TaskComment.task_id == i).order_by(TaskComment.created_at.asc())]


@router.post("/{i}/comments")
async def add_comment(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Task).filter(Task.id == i).first()
    if not t: raise HTTPException(404)
    body = await req.json()
    c = TaskComment(task_id=i, author_type="admin", author_id=u.id, author_name=u.full_name,
                    content=body.get("content", ""))
    db.add(c); db.commit()
    return {"ok": True, "id": c.id}


@router.post("/{i}/sop")
async def update_task_sop(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    t = db.query(Task).filter(Task.id == i).first()
    if not t: raise HTTPException(404)
    body = await req.json()
    t.task_sop = body.get("sop_content", ""); db.commit()
    return {"ok": True}


# ─── Recent comments log ───
@router.get("/comments/recent")
def recent_comments(db: Session = Depends(get_db), u: User = Depends(_auth)):
    comments = db.query(TaskComment).order_by(TaskComment.created_at.desc()).limit(20).all()
    result = []
    for c in comments:
        task = db.query(Task).filter(Task.id == c.task_id).first()
        result.append({"id": c.id, "task_id": c.task_id, "task_title": task.title if task else "—",
                       "author_type": c.author_type, "author_name": c.author_name,
                       "content": c.content, "created_at": c.created_at.isoformat() if c.created_at else None})
    return result
