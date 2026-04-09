from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import Optional
from ..database import get_db
from ..models import User, AutomationRun, AutomationRule, AIAction
from .deps import _auth

router = APIRouter(prefix="/automation", tags=["automation"])


@router.get("/runs")
def list_runs(limit: int = 50, db: Session = Depends(get_db), u: User = Depends(_auth)):
    runs = db.query(AutomationRun).order_by(AutomationRun.started_at.desc()).limit(limit).all()
    return [{
        "id": r.id, "job_name": r.job_name,
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
        "status": r.status,
        "items_checked": r.items_checked or 0,
        "items_flagged": r.items_flagged or 0,
        "error": r.error,
    } for r in runs]


@router.get("/rules")
def list_rules(db: Session = Depends(get_db), u: User = Depends(_auth)):
    rules = db.query(AutomationRule).order_by(AutomationRule.name).all()
    return [{
        "id": r.id, "name": r.name, "description": r.description,
        "trigger_type": r.trigger_type, "config": r.config or {},
        "is_enabled": bool(r.is_enabled),
        "require_approval": bool(r.require_approval),
        "notify_admin": bool(r.notify_admin),
        "last_run_at": r.last_run_at.isoformat() if r.last_run_at else None,
    } for r in rules]


@router.put("/rules/{rid}")
async def update_rule(rid: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    r = db.query(AutomationRule).filter(AutomationRule.id == rid).first()
    if not r: raise HTTPException(404)
    body = await req.json()
    if "is_enabled" in body: r.is_enabled = bool(body["is_enabled"])
    if "require_approval" in body: r.require_approval = bool(body["require_approval"])
    if "notify_admin" in body: r.notify_admin = bool(body["notify_admin"])
    if "config" in body and isinstance(body["config"], dict): r.config = body["config"]
    db.commit()
    return {"ok": True}


@router.get("/actions")
def list_actions(status: Optional[str] = None, limit: int = 100,
                 db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(AIAction)
    if status: q = q.filter(AIAction.status == status)
    actions = q.order_by(AIAction.proposed_at.desc()).limit(limit).all()
    return [{
        "id": a.id, "action_type": a.action_type,
        "target_type": a.target_type, "target_id": a.target_id,
        "payload": a.payload or {}, "reason": a.reason,
        "source_rule": a.source_rule, "status": a.status,
        "proposed_at": a.proposed_at.isoformat() if a.proposed_at else None,
        "reviewed_at": a.reviewed_at.isoformat() if a.reviewed_at else None,
        "reviewed_by": a.reviewed_by,
        "executed_at": a.executed_at.isoformat() if a.executed_at else None,
        "result": a.result,
    } for a in actions]


@router.post("/actions/{aid}/approve")
def approve_action(aid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Approve AND execute an action. Returns the execution result."""
    from ..automation.executors import execute_action
    a = db.query(AIAction).filter(AIAction.id == aid).first()
    if not a: raise HTTPException(404)
    # Mark reviewed
    from datetime import datetime
    a.reviewed_at = datetime.utcnow()
    a.reviewed_by = u.full_name
    db.commit()
    # Execute
    result = execute_action(db, aid, by_user=u.full_name)
    return result


@router.post("/actions/{aid}/reject")
def reject_action(aid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from datetime import datetime
    a = db.query(AIAction).filter(AIAction.id == aid).first()
    if not a: raise HTTPException(404)
    a.status = "rejected"
    a.reviewed_at = datetime.utcnow()
    a.reviewed_by = u.full_name
    db.commit()
    return {"ok": True}


@router.post("/actions/{aid}/undo")
def undo_action_endpoint(aid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Reverse a recently-executed action (within 24h)."""
    from ..automation.executors import undo_action
    return undo_action(db, aid, by_user=u.full_name)


@router.get("/execution-status")
def execution_status(db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Check if the kill switch is on or off"""
    from ..models import SystemSettings
    row = db.query(SystemSettings).filter(SystemSettings.id == 1).first()
    if not row:
        return {"enabled": True, "rate_limit": 20}
    return {"enabled": bool(getattr(row, 'automation_execution_enabled', True)), "rate_limit": 20}


@router.post("/execution-toggle")
def execution_toggle(db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Flip the global automation kill switch"""
    from ..models import SystemSettings
    row = db.query(SystemSettings).filter(SystemSettings.id == 1).first()
    if not row:
        row = SystemSettings(id=1)
        db.add(row)
    current = bool(getattr(row, 'automation_execution_enabled', True))
    row.automation_execution_enabled = not current
    db.commit()
    return {"ok": True, "enabled": row.automation_execution_enabled}


@router.post("/run-now/{job_name}")
def run_now(job_name: str, u: User = Depends(_auth)):
    """Manually trigger a specific automation job — useful for testing"""
    from ..automation import run_job_by_name
    try:
        run_job_by_name(job_name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.get("/ai-summary")
def ai_summary(db: Session = Depends(get_db), u: User = Depends(_auth)):
    """AI C-Suite widget data: latest brief + proposed action counts + top proposals"""
    from datetime import datetime, timedelta
    from ..models import ActivityLog
    # Counts by persona (from source_rule)
    proposed = db.query(AIAction).filter(AIAction.status == "proposed").order_by(AIAction.proposed_at.desc()).all()
    counts = {"coo": 0, "chro": 0, "cro": 0, "cto": 0, "cfo": 0, "cmo": 0, "ceo": 0, "other": 0}
    for a in proposed:
        src = (a.source_rule or "").lower()
        matched = False
        for p in ["coo", "chro", "cro", "cto", "cfo", "cmo", "ceo"]:
            if p in src:
                counts[p] += 1
                matched = True
                break
        if not matched:
            counts["other"] += 1
    # Top 5 most recent proposals
    top = []
    for a in proposed[:5]:
        persona = "other"
        for p in ["ceo", "coo", "chro", "cro", "cto", "cfo", "cmo"]:
            if p in (a.source_rule or "").lower():
                persona = p; break
        top.append({
            "id": a.id, "persona": persona,
            "action_type": a.action_type,
            "target_type": a.target_type, "target_id": a.target_id,
            "reason": a.reason, "proposed_at": a.proposed_at.isoformat() if a.proposed_at else None,
            "priority": (a.payload or {}).get("priority", "medium") if isinstance(a.payload, dict) else "medium",
        })
    # Latest CEO brief (within 24h)
    day_ago = datetime.utcnow() - timedelta(hours=24)
    latest_brief = db.query(AIAction).filter(
        AIAction.action_type == "strategic_brief",
        AIAction.proposed_at > day_ago,
    ).order_by(AIAction.proposed_at.desc()).first()
    brief_data = None
    if latest_brief:
        brief_data = {
            "reason": latest_brief.reason,
            "proposed_at": latest_brief.proposed_at.isoformat() if latest_brief.proposed_at else None,
        }
    # Recent AI activity (scans complete, failures)
    recent_scans = db.query(ActivityLog).filter(
        ActivityLog.actor_type == "ai",
        ActivityLog.created_at > day_ago,
    ).order_by(ActivityLog.created_at.desc()).limit(10).all()
    return {
        "counts": counts,
        "total_proposed": len(proposed),
        "top_proposals": top,
        "latest_brief": brief_data,
        "recent_scans": [
            {"action": s.action, "detail": s.detail, "created_at": s.created_at.isoformat() if s.created_at else None}
            for s in recent_scans
        ],
    }
