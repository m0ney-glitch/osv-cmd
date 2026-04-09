"""
OSV Automation — Turn D: Action Executors

Each executor takes a db session + AIAction row and actually performs the action.
Returns a dict with {"ok": bool, "result": str, "previous_state": dict} on success.
Idempotency-checked. Safe to call on already-executed actions (returns "already done").
"""
import json
from datetime import datetime, timedelta
from sqlalchemy.orm import Session
from ..models import (
    Task, Ticket, Talent, InternalStaff, Client, TalentAssignment,
    Notification, ActivityLog, AIAction, SystemSettings,
)


RATE_LIMIT_PER_MINUTE = 20  # safety cap


class ExecutionDisabled(Exception):
    pass


class RateLimited(Exception):
    pass


def _check_kill_switch(db: Session):
    """Raise ExecutionDisabled if admin has flipped the global kill switch off"""
    row = db.query(SystemSettings).filter(SystemSettings.id == 1).first()
    if row and hasattr(row, 'automation_execution_enabled') and row.automation_execution_enabled is False:
        raise ExecutionDisabled("Automation execution is disabled in Settings")


def _check_rate_limit(db: Session):
    """Raise RateLimited if >20 actions executed in last minute"""
    one_min_ago = datetime.utcnow() - timedelta(minutes=1)
    recent = db.query(AIAction).filter(
        AIAction.executed_at.isnot(None),
        AIAction.executed_at > one_min_ago,
    ).count()
    if recent >= RATE_LIMIT_PER_MINUTE:
        raise RateLimited(f"Rate limit: {RATE_LIMIT_PER_MINUTE} executions/min exceeded")


def _log(db: Session, action_type: str, detail: str, entity_type: str = "ai_action", entity_id: int = None):
    db.add(ActivityLog(
        actor_type="ai_executor", actor_name="AI Executor",
        action=action_type, entity_type=entity_type,
        entity_id=entity_id, detail=detail[:1000] if detail else None,
    ))


# ─── Individual executors ─────────────────────────────────────

def exec_assign_task(db: Session, action: AIAction) -> dict:
    """Assign an unassigned task to a talent"""
    task_id = action.target_id
    new_talent_id = (action.payload or {}).get("talent_id")
    if not new_talent_id:
        return {"ok": False, "result": "Missing talent_id in payload"}
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        return {"ok": False, "result": f"Task {task_id} no longer exists"}
    if task.talent_id is not None and task.talent_id != new_talent_id:
        return {"ok": False, "result": f"Task already assigned to talent #{task.talent_id} (state changed)"}
    if task.status == "completed":
        return {"ok": False, "result": "Task already completed (state changed)"}
    talent = db.query(Talent).filter(Talent.id == new_talent_id).first()
    if not talent:
        return {"ok": False, "result": f"Talent {new_talent_id} no longer exists"}

    previous_state = {"talent_id": task.talent_id}
    task.talent_id = new_talent_id
    task.last_edited_by_type = "ai"
    task.last_edited_by_id = 0
    task.last_edited_by_name = "AI Executor"
    task.last_edited_at = datetime.utcnow()

    # Notify the VA
    db.add(Notification(
        target_type="talent", target_id=new_talent_id,
        title=f"New task assigned: {task.title}",
        message=f"AI assigned this task to you. Reason: {action.reason or 'best match'}",
        severity="info", category="assignment",
    ))
    _log(db, "assigned_task", f"Task #{task.id} → {talent.full_name}", "task", task.id)
    return {"ok": True, "result": f"Task assigned to {talent.full_name}", "previous_state": previous_state}


def exec_reassign_task(db: Session, action: AIAction) -> dict:
    """Move a task from one VA to another"""
    task_id = action.target_id
    new_talent_id = (action.payload or {}).get("talent_id")
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        return {"ok": False, "result": f"Task {task_id} no longer exists"}
    if task.status == "completed":
        return {"ok": False, "result": "Task already completed"}
    old_talent_id = task.talent_id
    new_talent = db.query(Talent).filter(Talent.id == new_talent_id).first()
    if not new_talent:
        return {"ok": False, "result": f"Target talent {new_talent_id} does not exist"}

    previous_state = {"talent_id": old_talent_id}
    task.talent_id = new_talent_id
    task.last_edited_by_type = "ai"
    task.last_edited_by_name = "AI Executor"
    task.last_edited_at = datetime.utcnow()

    if old_talent_id:
        db.add(Notification(
            target_type="talent", target_id=old_talent_id,
            title=f"Task reassigned: {task.title}",
            message=f"This task has been moved off your list. Reason: {action.reason or ''}",
            severity="info", category="reassignment",
        ))
    db.add(Notification(
        target_type="talent", target_id=new_talent_id,
        title=f"Task assigned: {task.title}",
        message=f"AI reassigned this task to you. Reason: {action.reason or ''}",
        severity="info", category="assignment",
    ))
    _log(db, "reassigned_task", f"Task #{task.id}: {old_talent_id} → {new_talent.full_name}", "task", task.id)
    return {"ok": True, "result": f"Task moved to {new_talent.full_name}", "previous_state": previous_state}


def exec_escalate_ticket(db: Session, action: AIAction) -> dict:
    """Raise a ticket's priority"""
    ticket_id = action.target_id
    new_priority = (action.payload or {}).get("new_priority", "critical")
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not ticket:
        return {"ok": False, "result": f"Ticket {ticket_id} no longer exists"}
    if ticket.status in ("resolved", "closed"):
        return {"ok": False, "result": "Ticket already resolved"}

    previous_state = {"priority": ticket.priority}
    ticket.priority = new_priority
    ticket.last_edited_by_type = "ai"
    ticket.last_edited_by_name = "AI Executor"
    ticket.last_edited_at = datetime.utcnow()

    db.add(Notification(
        target_type="admin", target_id=1,
        title=f"Ticket escalated: {ticket.ref_code}",
        message=f"{ticket.title} → {new_priority}. Reason: {action.reason or ''}",
        severity="critical", category="escalation",
    ))
    _log(db, "escalated_ticket", f"{ticket.ref_code}: → {new_priority}", "ticket", ticket.id)
    return {"ok": True, "result": f"Priority raised to {new_priority}", "previous_state": previous_state}


def _create_admin_task(db: Session, title: str, description: str, priority: str = "high",
                       due_days: int = 2, client_id: int = None) -> Task:
    """Helper: create a new task in the admin's queue"""
    task = Task(
        title=title[:255],
        description=description[:2000],
        priority=priority,
        status="pending",
        client_id=client_id,
        due_date=datetime.utcnow() + timedelta(days=due_days),
        created_by_type="ai",
        created_by_id=0,
        created_by_name="AI Executor",
    )
    db.add(task); db.flush()
    return task


def exec_retention_outreach(db: Session, action: AIAction) -> dict:
    """Create an admin task: call this client, they're at churn risk"""
    client_id = action.target_id
    client = db.query(Client).filter(Client.id == client_id).first()
    if not client:
        return {"ok": False, "result": f"Client {client_id} no longer exists"}

    title = f"Retention call: {client.name}"
    desc = (f"AI CRO recommends reaching out to {client.name}.\n\n"
            f"Reason: {action.reason or 'At churn risk'}\n\n"
            f"Health score: {client.health_score or 'n/a'}\n"
            f"MRR: £{int(client.mrr or 0)}\n"
            f"Churn risk: {client.churn_risk or 'n/a'}")
    task = _create_admin_task(db, title, desc, priority="high", due_days=2, client_id=client.id)
    db.add(Notification(
        target_type="admin", target_id=1,
        title=f"Retention task created: {client.name}",
        message=f"AI created a high-priority retention task. MRR £{int(client.mrr or 0)}",
        severity="warning", category="retention",
    ))
    _log(db, "created_retention_task", f"Task #{task.id} for {client.name}", "task", task.id)
    return {"ok": True, "result": f"Task #{task.id} created", "previous_state": {"created_task_id": task.id}}


def exec_upsell_opportunity(db: Session, action: AIAction) -> dict:
    """Create an admin task: pitch upsell to this client"""
    client_id = action.target_id
    client = db.query(Client).filter(Client.id == client_id).first()
    if not client:
        return {"ok": False, "result": f"Client {client_id} no longer exists"}

    title = f"Upsell opportunity: {client.name}"
    desc = (f"AI CRO flagged {client.name} as upsell candidate.\n\n"
            f"Reason: {action.reason or 'Strong engagement'}\n\n"
            f"Current MRR: £{int(client.mrr or 0)}\n"
            f"Health score: {client.health_score or 'n/a'}")
    task = _create_admin_task(db, title, desc, priority="medium", due_days=7, client_id=client.id)
    _log(db, "created_upsell_task", f"Task #{task.id} for {client.name}", "task", task.id)
    return {"ok": True, "result": f"Task #{task.id} created", "previous_state": {"created_task_id": task.id}}


def exec_intervene_burnout(db: Session, action: AIAction) -> dict:
    """Create a check-in task when a VA/staff is burning out"""
    target_type = action.target_type
    target_id = action.target_id
    if target_type == "talent":
        person = db.query(Talent).filter(Talent.id == target_id).first()
    elif target_type == "staff":
        person = db.query(InternalStaff).filter(InternalStaff.id == target_id).first()
    else:
        return {"ok": False, "result": f"Unknown target_type {target_type}"}
    if not person:
        return {"ok": False, "result": f"{target_type} {target_id} no longer exists"}

    title = f"Burnout check-in: {person.full_name}"
    desc = (f"AI CHRO flagged {person.full_name} at burnout risk.\n\n"
            f"Reason: {action.reason or 'Capacity / overdue tasks'}\n\n"
            f"Recommended: 1:1 call, review workload, redistribute tasks if needed.")
    task = _create_admin_task(db, title, desc, priority="high", due_days=1)
    _log(db, "created_burnout_task", f"Task #{task.id} for {person.full_name}", "task", task.id)
    return {"ok": True, "result": f"Task #{task.id} created", "previous_state": {"created_task_id": task.id}}


def exec_generic_task(db: Session, action: AIAction) -> dict:
    """Fallback: create a generic admin review task with the AI's reason"""
    title = f"AI {action.action_type}: review"
    desc = (f"AI {(action.source_rule or '').replace('_', ' ')} action.\n\n"
            f"Type: {action.action_type}\n"
            f"Reason: {action.reason or 'No reason provided'}")
    task = _create_admin_task(db, title, desc, priority="medium", due_days=3)
    _log(db, f"created_generic_{action.action_type}", f"Task #{task.id}", "task", task.id)
    return {"ok": True, "result": f"Task #{task.id} created", "previous_state": {"created_task_id": task.id}}


def exec_strategic_brief(db: Session, action: AIAction) -> dict:
    """Strategic briefs aren't executable — mark acknowledged"""
    return {"ok": True, "result": "Acknowledged (no action to execute)", "previous_state": {}}


# ─── Dispatch ─────────────────────────────────────

EXECUTORS = {
    "assign_task": exec_assign_task,
    "reassign_task": exec_reassign_task,
    "escalate_ticket": exec_escalate_ticket,
    "retention_outreach": exec_retention_outreach,
    "upsell_opportunity": exec_upsell_opportunity,
    "intervene_burnout": exec_intervene_burnout,
    "strategic_brief": exec_strategic_brief,
    # Everything else → generic task creation
    "performance_review": exec_generic_task,
    "hire_recommendation": exec_generic_task,
    "promote": exec_generic_task,
    "training": exec_generic_task,
    "flag_burnout": exec_generic_task,
    "operational_review": exec_generic_task,
    "rebalance_capacity": exec_generic_task,
    "fix_automation": exec_generic_task,
    "monitor_system": exec_generic_task,
    "improve_workflow": exec_generic_task,
    "cashflow_alert": exec_generic_task,
    "margin_review": exec_generic_task,
    "concentration_risk": exec_generic_task,
    "lead_generation": exec_generic_task,
    "positioning": exec_generic_task,
    "channel_expansion": exec_generic_task,
    "executive_call": exec_generic_task,
    "discount_offer": exec_generic_task,
}


def execute_action(db: Session, action_id: int, by_user: str = "admin") -> dict:
    """
    Main entry point. Takes an AIAction id, finds the right executor,
    runs it, updates the status and result, returns the outcome.
    """
    action = db.query(AIAction).filter(AIAction.id == action_id).first()
    if not action:
        return {"ok": False, "error": "Action not found"}

    if action.status == "executed" or action.status == "auto_executed":
        return {"ok": True, "error": "Already executed", "already_done": True}
    if action.status == "rejected":
        return {"ok": False, "error": "Action was rejected"}
    if action.status == "failed":
        return {"ok": False, "error": "Action previously failed"}

    # Safety checks
    try:
        _check_kill_switch(db)
    except ExecutionDisabled as e:
        return {"ok": False, "error": str(e)}
    try:
        _check_rate_limit(db)
    except RateLimited as e:
        return {"ok": False, "error": str(e)}

    executor = EXECUTORS.get(action.action_type, exec_generic_task)

    try:
        result = executor(db, action)
    except Exception as e:
        action.status = "failed"
        action.result = json.dumps({"error": str(e)[:500]})
        action.executed_at = datetime.utcnow()
        _log(db, "execution_failed", f"{action.action_type}: {str(e)[:200]}", "ai_action", action.id)
        db.commit()
        return {"ok": False, "error": str(e)}

    if result.get("ok"):
        action.status = "executed"
        action.result = json.dumps({
            "message": result.get("result", ""),
            "previous_state": result.get("previous_state", {}),
            "executed_by": by_user,
        })
        action.executed_at = datetime.utcnow()
        action.reviewed_by = by_user
    else:
        action.status = "failed"
        action.result = json.dumps({"error": result.get("result", "Unknown error")})
        action.executed_at = datetime.utcnow()
        _log(db, "execution_failed", f"{action.action_type}: {result.get('result', '')}", "ai_action", action.id)

    db.commit()
    return result


def undo_action(db: Session, action_id: int, by_user: str = "admin") -> dict:
    """
    Reverse a recently-executed action (within 24h window).
    Restores the previous state stored in action.result.previous_state.
    """
    action = db.query(AIAction).filter(AIAction.id == action_id).first()
    if not action:
        return {"ok": False, "error": "Action not found"}
    if action.status not in ("executed", "auto_executed"):
        return {"ok": False, "error": f"Cannot undo action in status '{action.status}'"}

    # 24h window
    if action.executed_at and (datetime.utcnow() - action.executed_at) > timedelta(hours=24):
        return {"ok": False, "error": "Undo window (24h) has expired"}

    try:
        result_data = json.loads(action.result or "{}")
    except Exception:
        return {"ok": False, "error": "Cannot parse execution result"}

    prev = result_data.get("previous_state", {})

    try:
        # Reverse based on action_type
        if action.action_type in ("assign_task", "reassign_task"):
            task = db.query(Task).filter(Task.id == action.target_id).first()
            if not task:
                return {"ok": False, "error": "Task no longer exists"}
            task.talent_id = prev.get("talent_id")
            task.last_edited_by_name = "AI Executor (undo)"
            task.last_edited_at = datetime.utcnow()
            msg = f"Task #{task.id} reverted to talent #{prev.get('talent_id')}"
        elif action.action_type == "escalate_ticket":
            ticket = db.query(Ticket).filter(Ticket.id == action.target_id).first()
            if not ticket:
                return {"ok": False, "error": "Ticket no longer exists"}
            ticket.priority = prev.get("priority") or "medium"
            ticket.last_edited_by_name = "AI Executor (undo)"
            ticket.last_edited_at = datetime.utcnow()
            msg = f"Ticket {ticket.ref_code} priority reverted to {prev.get('priority')}"
        elif "created_task_id" in prev:
            # For create-task type actions, delete the created task if still pending
            t = db.query(Task).filter(Task.id == prev["created_task_id"]).first()
            if t and t.status == "pending":
                db.delete(t)
                msg = f"Deleted created task #{prev['created_task_id']}"
            else:
                return {"ok": False, "error": "Created task no longer pending — cannot safely undo"}
        else:
            return {"ok": False, "error": f"No undo logic for action_type {action.action_type}"}

        action.status = "undone"
        existing_result = result_data
        existing_result["undone_at"] = datetime.utcnow().isoformat()
        existing_result["undone_by"] = by_user
        action.result = json.dumps(existing_result)
        _log(db, "undone_action", msg, "ai_action", action.id)
        db.commit()
        return {"ok": True, "result": msg}
    except Exception as e:
        db.rollback()
        return {"ok": False, "error": str(e)}
