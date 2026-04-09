"""
OSV Automation Core — Turn B
Background scheduler that scans for issues and proposes actions.
"""
from datetime import datetime, timedelta
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_
from ..database import SessionLocal
from ..models import (
    Task, Ticket, Talent, InternalStaff, Client, TalentAssignment,
    TaskComment, Notification, ActivityLog,
    AutomationRun, AutomationRule, AIAction, AutomationCooldown,
)


COOLDOWN_MINUTES = 60  # Don't re-flag the same entity within 60 min


# ─── Helpers ─────────────────────────────────────────────────

def _is_cooled(db: Session, rule: str, entity_type: str, entity_id: int) -> bool:
    """True if we flagged this entity within cooldown window already"""
    cutoff = datetime.utcnow() - timedelta(minutes=COOLDOWN_MINUTES)
    existing = db.query(AutomationCooldown).filter(
        AutomationCooldown.rule_name == rule,
        AutomationCooldown.entity_type == entity_type,
        AutomationCooldown.entity_id == entity_id,
        AutomationCooldown.last_triggered > cutoff,
    ).first()
    return existing is not None


def _touch_cooldown(db: Session, rule: str, entity_type: str, entity_id: int):
    existing = db.query(AutomationCooldown).filter(
        AutomationCooldown.rule_name == rule,
        AutomationCooldown.entity_type == entity_type,
        AutomationCooldown.entity_id == entity_id,
    ).first()
    if existing:
        existing.last_triggered = datetime.utcnow()
    else:
        db.add(AutomationCooldown(
            rule_name=rule, entity_type=entity_type,
            entity_id=entity_id, last_triggered=datetime.utcnow()
        ))


def _log_activity(db: Session, action: str, entity_type: str, entity_id: int, detail: str):
    db.add(ActivityLog(
        actor_type="system", actor_name="automation",
        action=action, entity_type=entity_type,
        entity_id=entity_id, detail=detail[:1000] if detail else None,
    ))


def _notify_admin(db: Session, title: str, message: str, severity: str = "info", category: str = "automation"):
    db.add(Notification(
        target_type="admin", target_id=1,
        title=title, message=message,
        severity=severity, category=category,
    ))
    # Telegram gated by per-category settings
    if _telegram_allowed(db, category, severity):
        _send_telegram(title, message, severity)


def _telegram_allowed(db: Session, category: str, severity: str) -> bool:
    """Check SystemSettings to see if this category should push to Telegram"""
    try:
        from ..models import SystemSettings
        row = db.query(SystemSettings).filter(SystemSettings.id == 1).first()
        if not row or not row.telegram_enabled:
            return False
        cats = row.telegram_categories or {}
        # Map our internal category names to settings keys
        key_map = {
            "sla": "sla_breach",
            "overdue": "overdue_task",
            "capacity": "over_capacity",
            "at_risk": "at_risk_client",
            "churn": "churn",
            "burnout": "burnout",
            "ceo_scan": "ceo_scan",
        }
        setting_key = key_map.get(category, category)
        return bool(cats.get(setting_key, False))
    except Exception:
        # Fallback: allow criticals only if settings unreadable
        return severity == "critical"


def _send_telegram(title: str, message: str, severity: str):
    """Fire-and-forget Telegram notification from sync code"""
    try:
        from ..services.telegram import tg_send
        emoji = {"critical": "🔴", "warning": "🟠", "info": "🔵"}.get(severity, "⚪")
        text = f"{emoji} <b>{title}</b>\n{message}"
        # Run the async send synchronously — scheduler threads don't have an event loop
        import asyncio
        try:
            loop = asyncio.new_event_loop()
            loop.run_until_complete(tg_send(text))
            loop.close()
        except Exception:
            pass
    except Exception:
        pass  # never let telegram errors break a scan


def _propose_action(db: Session, action_type: str, target_type: str, target_id: int,
                     payload: dict, reason: str, source_rule: str):
    """Create an AIAction. If rule has require_approval=False, also execute immediately."""
    action = AIAction(
        action_type=action_type, target_type=target_type, target_id=target_id,
        payload=payload, reason=reason, source_rule=source_rule, status="proposed",
    )
    db.add(action)
    db.flush()  # get an ID
    # Check if this rule should auto-execute
    rule = db.query(AutomationRule).filter(AutomationRule.name == source_rule).first()
    if rule and rule.require_approval is False and rule.is_enabled:
        try:
            from .executors import execute_action
            db.commit()  # flush the proposed row first
            result = execute_action(db, action.id, by_user="auto-execute")
            if result.get("ok"):
                action.status = "auto_executed"
                db.commit()
        except Exception as e:
            print(f"[AUTO-EXEC] failed for action #{action.id}: {e}")


def _rule_enabled(db: Session, name: str) -> bool:
    r = db.query(AutomationRule).filter(AutomationRule.name == name).first()
    if not r:
        return True  # default: enabled if no rule row
    return bool(r.is_enabled)


# ─── Detection jobs ─────────────────────────────────────────────────

def scan_overdue_tasks(db: Session) -> dict:
    """Flag tasks that are past due_date and not completed"""
    now = datetime.utcnow()
    tasks = db.query(Task).filter(
        Task.due_date.isnot(None),
        Task.due_date < now,
        Task.status != "completed",
    ).all()
    flagged = 0
    for t in tasks:
        if _is_cooled(db, "overdue_task", "task", t.id):
            continue
        hours_overdue = int((now - t.due_date).total_seconds() / 3600)
        _log_activity(db, "task_overdue", "task", t.id,
                      f"Task '{t.title}' is {hours_overdue}h overdue")
        _notify_admin(db,
                      f"Task overdue: {t.title}",
                      f"Task #{t.id} is {hours_overdue}h past its deadline",
                      severity="warning", category="overdue")
        _touch_cooldown(db, "overdue_task", "task", t.id)
        flagged += 1
    return {"checked": len(tasks), "flagged": flagged}


def scan_sla_breaches(db: Session) -> dict:
    """Detect response/resolution SLA breaches on tickets"""
    now = datetime.utcnow()
    open_tickets = db.query(Ticket).filter(
        Ticket.status.notin_(["resolved", "closed"])
    ).all()
    flagged = 0
    for t in open_tickets:
        if not t.created_at:
            continue
        age_min = (now - t.created_at).total_seconds() / 60
        breached = False
        reason = ""
        # Response SLA
        if not t.first_response_at and t.sla_response_minutes and age_min > t.sla_response_minutes:
            breached = True
            reason = f"No response after {int(age_min)}min (SLA: {t.sla_response_minutes}min)"
        # Resolution SLA
        if t.sla_resolution_minutes and age_min > t.sla_resolution_minutes:
            breached = True
            reason = f"Not resolved after {int(age_min)}min (SLA: {t.sla_resolution_minutes}min)"
        if breached:
            if not t.sla_breached:
                t.sla_breached = True
            if _is_cooled(db, "sla_breach", "ticket", t.id):
                continue
            _log_activity(db, "sla_breach", "ticket", t.id,
                          f"{t.ref_code}: {reason}")
            _notify_admin(db,
                          f"SLA breach: {t.ref_code}",
                          f"{t.title} — {reason}",
                          severity="critical", category="sla")
            _touch_cooldown(db, "sla_breach", "ticket", t.id)
            # Critical-priority breaches trigger COO scan
            if t.priority == "critical":
                _trigger_ai_scan("coo", "ticket", t.id)
            flagged += 1
    return {"checked": len(open_tickets), "flagged": flagged}


def scan_va_capacity(db: Session) -> dict:
    """Check if any VA is over their capacity"""
    talents = db.query(Talent).filter(Talent.status == "active").all()
    flagged = 0
    for v in talents:
        # Sum hours from active assignments
        assignments = db.query(TalentAssignment).filter(
            TalentAssignment.talent_id == v.id,
            TalentAssignment.is_active == True,
        ).all()
        assigned_hours = sum(a.hours_per_week or 0 for a in assignments)
        capacity = v.weekly_capacity_hours or 40
        if capacity <= 0:
            continue
        util_pct = (assigned_hours / capacity) * 100
        if util_pct > 100:
            if _is_cooled(db, "over_capacity", "talent", v.id):
                continue
            _log_activity(db, "over_capacity", "talent", v.id,
                          f"{v.full_name}: {int(util_pct)}% capacity ({assigned_hours}h / {capacity}h)")
            severity = "critical" if util_pct > 120 else "warning"
            _notify_admin(db,
                          f"VA over capacity: {v.full_name}",
                          f"{int(util_pct)}% utilised ({assigned_hours}h assigned, {capacity}h capacity)",
                          severity=severity, category="capacity")
            _touch_cooldown(db, "over_capacity", "talent", v.id)
            flagged += 1
    return {"checked": len(talents), "flagged": flagged}


def scan_at_risk_clients(db: Session) -> dict:
    """Flag clients as at-risk based on tickets, activity, SLA"""
    now = datetime.utcnow()
    clients = db.query(Client).filter(Client.status == "active").all()
    flagged = 0
    for c in clients:
        reasons = []
        # Unresolved tickets
        unresolved = db.query(Ticket).filter(
            Ticket.client_id == c.id,
            Ticket.status.notin_(["resolved", "closed"]),
        ).count()
        if unresolved >= 1:
            reasons.append(f"{unresolved} unresolved ticket{'s' if unresolved > 1 else ''}")
        # SLA breaches in last 7 days
        week_ago = now - timedelta(days=7)
        recent_breaches = db.query(Ticket).filter(
            Ticket.client_id == c.id,
            Ticket.sla_breached == True,
            Ticket.created_at > week_ago,
        ).count()
        if recent_breaches > 0:
            reasons.append(f"{recent_breaches} SLA breach(es) in last 7 days")
        # Low CSAT (0-100 scale, flag if below 60)
        if c.csat_score is not None and c.csat_score < 60:
            reasons.append(f"CSAT {c.csat_score:.0f}/100")
        # No activity in last 14 days on their tasks
        fortnight_ago = now - timedelta(days=14)
        recent_task_activity = db.query(Task).filter(
            Task.client_id == c.id,
            Task.last_edited_at > fortnight_ago,
        ).count()
        if recent_task_activity == 0:
            any_tasks = db.query(Task).filter(Task.client_id == c.id).count()
            if any_tasks > 0:
                reasons.append("No task activity in 14 days")
        was_at_risk = bool(c.at_risk)
        now_at_risk = len(reasons) > 0
        prev_reasons = "; ".join(c.risk_factors or [])
        new_reasons = "; ".join(reasons) if reasons else ""
        if now_at_risk != was_at_risk or (now_at_risk and prev_reasons != new_reasons):
            c.at_risk = now_at_risk
            c.risk_factors = reasons if reasons else []
            if now_at_risk and not _is_cooled(db, "at_risk_client", "client", c.id):
                _log_activity(db, "flagged_at_risk", "client", c.id,
                              f"{c.name}: {new_reasons}")
                _notify_admin(db,
                              f"Client at risk: {c.name}",
                              new_reasons or "Multiple risk factors",
                              severity="warning", category="at_risk")
                _touch_cooldown(db, "at_risk_client", "client", c.id)
                flagged += 1
    return {"checked": len(clients), "flagged": flagged}


def propose_auto_assignments(db: Session) -> dict:
    """For unassigned tasks, propose which VA should handle them"""
    unassigned = db.query(Task).filter(
        Task.talent_id.is_(None),
        Task.status.in_(["pending", "in_progress"]),
    ).all()
    talents = db.query(Talent).filter(Talent.status == "active").all()
    if not talents:
        return {"checked": 0, "flagged": 0}
    proposals = 0
    for t in unassigned:
        if _is_cooled(db, "auto_assign", "task", t.id):
            continue
        best = None
        best_score = -999
        best_reason = ""
        haystack = ((t.title or "") + " " + (t.description or "")).lower()
        # Get client country for location match
        client_country = None
        if t.client_id:
            cl = db.query(Client).filter(Client.id == t.client_id).first()
            if cl:
                client_country = (cl.country or "").lower() if hasattr(cl, 'country') else None
        for v in talents:
            score = 0
            reasons = []
            # Skill match
            skills = v.skills or []
            skill_hits = [s for s in skills if s and s.lower() in haystack]
            if skill_hits:
                score += 10 * len(skill_hits)
                reasons.append(f"skills: {','.join(skill_hits[:3])}")
            # Location match
            if client_country and v.location_country and client_country == v.location_country.lower():
                score += 5
                reasons.append("same country")
            # Capacity free
            assigned_hours = sum(
                a.hours_per_week or 0
                for a in db.query(TalentAssignment).filter(
                    TalentAssignment.talent_id == v.id,
                    TalentAssignment.is_active == True,
                ).all()
            )
            capacity = v.weekly_capacity_hours or 40
            free = capacity - assigned_hours
            if free > 0:
                score += min(free, 20)
                reasons.append(f"{free}h free")
            else:
                score -= 5
            # Score penalty
            if (v.overall_score or 80) < 70:
                score -= 10
            if score > best_score:
                best_score = score
                best = v
                best_reason = ", ".join(reasons) if reasons else "available"
        if best and best_score > 0:
            _propose_action(
                db, "assign_task", "task", t.id,
                {"talent_id": best.id, "talent_name": best.full_name},
                f"Best match for '{t.title}': {best.full_name} ({best_reason})",
                "auto_assign",
            )
            _log_activity(db, "proposed_assignment", "task", t.id,
                          f"Proposed {best.full_name} for '{t.title}' — {best_reason}")
            _touch_cooldown(db, "auto_assign", "task", t.id)
            proposals += 1
    return {"checked": len(unassigned), "flagged": proposals}


# ─── Scoring jobs (hourly) ─────────────────────────────────────────────

def recalc_va_scores(db: Session) -> dict:
    """Update every active VA's overall_score based on their recent performance"""
    now = datetime.utcnow()
    talents = db.query(Talent).filter(Talent.status == "active").all()
    updated = 0
    for v in talents:
        # Completion rate (40%)
        all_tasks = db.query(Task).filter(Task.talent_id == v.id).all()
        total = len(all_tasks)
        if total == 0:
            # New VA — leave score alone
            continue
        completed = sum(1 for t in all_tasks if t.status == "completed")
        completion_rate = (completed / total) * 100

        # On-time rate (30%)
        completed_with_deadline = [t for t in all_tasks if t.status == "completed" and t.due_date and t.completed_at]
        if completed_with_deadline:
            on_time = sum(1 for t in completed_with_deadline if t.completed_at <= t.due_date)
            on_time_rate = (on_time / len(completed_with_deadline)) * 100
        else:
            on_time_rate = 100  # no data → don't penalise

        # SLA compliance (20%)
        all_tickets = db.query(Ticket).filter(Ticket.talent_id == v.id).all()
        if all_tickets:
            breached = sum(1 for t in all_tickets if t.sla_breached)
            sla_compliance = ((len(all_tickets) - breached) / len(all_tickets)) * 100
        else:
            sla_compliance = 100

        # Activity score (10%) — based on last edit or last seen
        last_active = v.last_seen_at
        # Also check recent task updates and comments
        recent_task = db.query(Task).filter(
            Task.talent_id == v.id,
            Task.last_edited_at.isnot(None),
        ).order_by(Task.last_edited_at.desc()).first()
        if recent_task and recent_task.last_edited_at:
            if not last_active or recent_task.last_edited_at > last_active:
                last_active = recent_task.last_edited_at
        if last_active:
            days_since = (now - last_active).days
            if days_since <= 7:
                activity_score = 100
            elif days_since <= 14:
                activity_score = 70
            elif days_since <= 30:
                activity_score = 40
            else:
                activity_score = 0
        else:
            activity_score = 50  # no data, neutral

        # Weighted sum
        overall = (
            completion_rate * 0.40 +
            on_time_rate * 0.30 +
            sla_compliance * 0.20 +
            activity_score * 0.10
        )
        v.overall_score = round(overall, 1)
        v.productivity_score = round(completion_rate, 1)
        v.reliability_score = round(on_time_rate, 1)
        v.quality_score = round(sla_compliance, 1)
        v.communication_score = round(activity_score, 1)
        updated += 1
    return {"checked": len(talents), "flagged": updated}


# ─── Job wrapper ─────────────────────────────────────────────────

def _run_job(job_name: str, fn):
    """Wraps a job: creates AutomationRun row, catches errors, commits"""
    db = SessionLocal()
    run = AutomationRun(job_name=job_name, started_at=datetime.utcnow(), status="running")
    db.add(run); db.commit(); db.refresh(run)
    try:
        if not _rule_enabled(db, job_name):
            run.status = "disabled"
            run.finished_at = datetime.utcnow()
            db.commit()
            return
        result = fn(db)
        run.items_checked = result.get("checked", 0)
        run.items_flagged = result.get("flagged", 0)
        run.status = "ok"
        run.finished_at = datetime.utcnow()
        db.commit()
    except Exception as e:
        run.status = "error"
        run.error = str(e)[:2000]
        run.finished_at = datetime.utcnow()
        try:
            db.commit()
        except Exception:
            db.rollback()
        print(f"[AUTOMATION] {job_name} error: {e}")
        # If 3+ errors in last hour for this job, trigger CTO scan
        try:
            hour_ago = datetime.utcnow() - timedelta(hours=1)
            err_count = db.query(AutomationRun).filter(
                AutomationRun.job_name == job_name,
                AutomationRun.status == "error",
                AutomationRun.started_at > hour_ago,
            ).count()
            if err_count >= 3:
                _trigger_ai_scan("cto", "automation", 0)
        except Exception:
            pass
    finally:
        db.close()


def run_all_5min_jobs():
    _run_job("overdue_task", scan_overdue_tasks)
    _run_job("sla_breach", scan_sla_breaches)
    _run_job("over_capacity", scan_va_capacity)
    _run_job("at_risk_client", scan_at_risk_clients)
    _run_job("auto_assign", propose_auto_assignments)


def run_hourly_jobs():
    _run_job("va_scores", recalc_va_scores)
    _run_job("client_health", recalc_client_health)
    _run_job("burnout_scan", scan_burnout)
    _run_job("revenue_forecast", recalc_revenue_forecast)


def run_job_by_name(name: str):
    """Manual trigger for testing"""
    jobs = {
        "overdue_task": scan_overdue_tasks,
        "sla_breach": scan_sla_breaches,
        "over_capacity": scan_va_capacity,
        "at_risk_client": scan_at_risk_clients,
        "auto_assign": propose_auto_assignments,
        "va_scores": recalc_va_scores,
        "client_health": recalc_client_health,
        "burnout_scan": scan_burnout,
        "revenue_forecast": recalc_revenue_forecast,
    }
    if name not in jobs:
        raise ValueError(f"Unknown job: {name}")
    _run_job(name, jobs[name])


# ─── Seed default rules ─────────────────────────────────────────────

def seed_default_rules(db: Session):
    """Insert default rule rows on first startup if missing"""
    defaults = [
        ("overdue_task", "Flag tasks past their due date", "overdue_task",
         {"cooldown_min": 60}, True, False),
        ("sla_breach", "Detect SLA breaches on open tickets", "sla_breach",
         {"cooldown_min": 60}, True, False),
        ("over_capacity", "Flag VAs working over their weekly capacity", "capacity",
         {"threshold_pct": 100, "critical_pct": 120}, True, False),
        ("at_risk_client", "Flag clients with risk factors", "at_risk_client",
         {"min_unresolved": 1, "lookback_days": 14}, True, False),
        ("auto_assign", "Propose best VA for unassigned tasks", "auto_assign",
         {"min_score": 1}, True, True),  # auto_assign requires approval
        ("va_scores", "Recalculate VA overall scores hourly", "scoring",
         {}, True, False),
        ("client_health", "Compute client health scores (0-100)", "scoring",
         {"weights": {"ticket": 0.30, "sla": 0.25, "activity": 0.20, "csat": 0.15, "payment": 0.10}}, True, False),
        ("burnout_scan", "Detect burnout risk for talent and staff", "burnout",
         {"high_pct": 110, "medium_pct": 100}, True, False),
        ("revenue_forecast", "Update cached revenue forecast metrics", "metrics",
         {}, True, False),
    ]
    for name, desc, trig, cfg, enabled, req_approval in defaults:
        existing = db.query(AutomationRule).filter(AutomationRule.name == name).first()
        if not existing:
            db.add(AutomationRule(
                name=name, description=desc, trigger_type=trig,
                config=cfg, is_enabled=enabled, require_approval=req_approval,
                notify_admin=True,
            ))
    db.commit()


# ═══════════════════ TURN C — PREDICTIVE SCORING ═══════════════════

def recalc_client_health(db: Session) -> dict:
    """Calculate 0-100 health score for every active client"""
    from ..models import Client, Ticket, Task, SystemMetrics
    now = datetime.utcnow()
    clients = db.query(Client).filter(Client.status == "active").all()
    updated = 0
    for c in clients:
        # 1. Ticket health (30%)
        open_tickets = db.query(Ticket).filter(
            Ticket.client_id == c.id,
            Ticket.status.notin_(["resolved", "closed"]),
        ).all()
        n_open = len(open_tickets)
        if n_open == 0:
            ticket_health = 100
        elif n_open == 1:
            ticket_health = 80
        elif n_open <= 3:
            ticket_health = 60
        elif n_open <= 5:
            ticket_health = 40
        else:
            ticket_health = 20
        # Critical-priority penalty
        critical_open = sum(1 for t in open_tickets if t.priority == "critical")
        if critical_open:
            ticket_health = max(0, ticket_health - 20)

        # 2. SLA health (25%) — last 30 days of resolved tickets
        thirty_days_ago = now - timedelta(days=30)
        recent_resolved = db.query(Ticket).filter(
            Ticket.client_id == c.id,
            Ticket.status == "resolved",
            Ticket.created_at > thirty_days_ago,
        ).all()
        if recent_resolved:
            breached = sum(1 for t in recent_resolved if t.sla_breached)
            sla_health = ((len(recent_resolved) - breached) / len(recent_resolved)) * 100
        else:
            sla_health = 100  # no data → benefit of doubt

        # 3. Activity health (20%) — task edits last 14 days
        fortnight_ago = now - timedelta(days=14)
        recent_activity = db.query(Task).filter(
            Task.client_id == c.id,
            Task.last_edited_at.isnot(None),
            Task.last_edited_at > fortnight_ago,
        ).count()
        if recent_activity >= 10: activity_health = 100
        elif recent_activity >= 5: activity_health = 80
        elif recent_activity >= 2: activity_health = 60
        elif recent_activity == 1: activity_health = 40
        else: activity_health = 20

        # 4. CSAT health (15%)
        if c.csat_score is not None and c.csat_score > 0:
            csat_health = min(100, c.csat_score)
        else:
            csat_health = 70  # no data → neutral

        # 5. Payment health (10%) — simplified (no invoice model wired yet)
        # Default to 100 for now; can be extended when finance module is wired
        payment_health = 100

        overall = (
            ticket_health * 0.30 +
            sla_health * 0.25 +
            activity_health * 0.20 +
            csat_health * 0.15 +
            payment_health * 0.10
        )
        new_score = round(overall, 1)

        # Update fields + determine risk
        old_score = c.health_score or 80
        c.health_score = new_score
        c.health_last_calc = now

        # Churn risk based on bands
        if new_score >= 70:
            new_churn = "low"
        elif new_score >= 50:
            new_churn = "medium"
        else:
            new_churn = "high"
        old_churn = c.churn_risk or "low"

        # At-risk if score < 60
        new_at_risk = new_score < 60
        old_at_risk = bool(c.at_risk)
        c.at_risk = new_at_risk
        c.churn_risk = new_churn
        updated += 1

        # Alert on transition
        if new_churn != old_churn and not _is_cooled(db, "churn_transition", "client", c.id):
            direction = "↑" if ["low","medium","high"].index(new_churn) > ["low","medium","high"].index(old_churn) else "↓"
            _log_activity(db, "churn_risk_change", "client", c.id,
                          f"{c.name}: {old_churn} {direction} {new_churn} (health {new_score})")
            if new_churn == "high" and (c.mrr or 0) > 0:
                _notify_admin(db,
                              f"Client churn risk HIGH: {c.name}",
                              f"Health score {new_score}, MRR £{int(c.mrr or 0)} at risk",
                              severity="critical", category="churn")
                # Trigger CRO scan (4h cooldown per persona)
                _trigger_ai_scan("cro", "client", c.id)
            _touch_cooldown(db, "churn_transition", "client", c.id)
    return {"checked": len(clients), "flagged": updated}


def _trigger_ai_scan(persona: str, entity_type: str, entity_id: int):
    """Fire an AI persona scan in a background-safe way (4h per-entity cooldown)"""
    try:
        db = SessionLocal()
        try:
            # Per-entity cooldown so one client doesn't fire 20 CRO scans/hour
            rule = f"ai_trigger_{persona}"
            cutoff = datetime.utcnow() - timedelta(hours=4)
            recent = db.query(AutomationCooldown).filter(
                AutomationCooldown.rule_name == rule,
                AutomationCooldown.entity_type == entity_type,
                AutomationCooldown.entity_id == entity_id,
                AutomationCooldown.last_triggered > cutoff,
            ).first()
            if recent:
                return
            # Touch cooldown first
            existing = db.query(AutomationCooldown).filter(
                AutomationCooldown.rule_name == rule,
                AutomationCooldown.entity_type == entity_type,
                AutomationCooldown.entity_id == entity_id,
            ).first()
            if existing:
                existing.last_triggered = datetime.utcnow()
            else:
                db.add(AutomationCooldown(
                    rule_name=rule, entity_type=entity_type,
                    entity_id=entity_id, last_triggered=datetime.utcnow()
                ))
            db.commit()
        finally:
            db.close()
        # Fire the actual scan (lazy import to avoid circular)
        from .ai_scans import run_persona_scan
        run_persona_scan(persona, force=True)
    except Exception as e:
        print(f"[AI-TRIGGER] {persona} scan failed: {e}")


def scan_burnout(db: Session) -> dict:
    """Detect burnout risk for talent + internal staff"""
    from ..models import Talent, InternalStaff, Task, TalentAssignment
    now = datetime.utcnow()
    flagged = 0

    # ── Talent ──
    talents = db.query(Talent).filter(Talent.status == "active").all()
    for v in talents:
        assignments = db.query(TalentAssignment).filter(
            TalentAssignment.talent_id == v.id,
            TalentAssignment.is_active == True,
        ).all()
        assigned_hours = sum(a.hours_per_week or 0 for a in assignments)
        capacity = v.weekly_capacity_hours or 40
        util_pct = (assigned_hours / capacity * 100) if capacity > 0 else 0

        # Overdue task count
        overdue = db.query(Task).filter(
            Task.talent_id == v.id,
            Task.due_date.isnot(None),
            Task.due_date < now,
            Task.status != "completed",
        ).count()

        # Burnout heuristic
        new_burnout = "low"
        if util_pct > 110:
            new_burnout = "high"
        elif util_pct > 100:
            new_burnout = "medium"
        elif util_pct >= 95 and overdue >= 3:
            new_burnout = "medium"

        old_burnout = v.burnout_risk or "low"
        v.burnout_risk = new_burnout

        # Talent churn = HIGH burnout OR score dropped heavily OR 30d inactive
        new_churn = "low"
        if new_burnout == "high":
            new_churn = "high"
        elif (v.trend_30d or 0) < -15:
            new_churn = "medium"
        elif v.last_seen_at and (now - v.last_seen_at).days > 30:
            new_churn = "medium"
        v.churn_risk = new_churn

        if new_burnout != old_burnout and new_burnout != "low":
            if not _is_cooled(db, "burnout_transition", "talent", v.id):
                _log_activity(db, "burnout_risk", "talent", v.id,
                              f"{v.full_name}: burnout {old_burnout}→{new_burnout} ({int(util_pct)}% capacity, {overdue} overdue)")
                if new_burnout == "high":
                    _notify_admin(db,
                                  f"VA burnout HIGH: {v.full_name}",
                                  f"{int(util_pct)}% capacity, {overdue} overdue tasks",
                                  severity="critical", category="burnout")
                    _trigger_ai_scan("chro", "talent", v.id)
                _touch_cooldown(db, "burnout_transition", "talent", v.id)
                flagged += 1

    # ── Internal staff ──
    staff = db.query(InternalStaff).filter(InternalStaff.status == "active").all()
    for s in staff:
        # Staff don't have TalentAssignment but we can look at Task.talent_id equivalent
        # For now, use overall_score trend and overdue tasks only
        overdue = db.query(Task).filter(
            Task.last_edited_by_type == "staff",
            Task.last_edited_by_id == s.id,
            Task.due_date.isnot(None),
            Task.due_date < now,
            Task.status != "completed",
        ).count()

        new_burnout = "low"
        if overdue >= 5:
            new_burnout = "high"
        elif overdue >= 3:
            new_burnout = "medium"

        old_burnout = s.burnout_risk or "low"
        s.burnout_risk = new_burnout

        new_churn = "low"
        if new_burnout == "high":
            new_churn = "high"
        elif (s.trend_30d or 0) < -15:
            new_churn = "medium"
        elif s.last_seen_at and (now - s.last_seen_at).days > 30:
            new_churn = "medium"
        s.churn_risk = new_churn

        if new_burnout != old_burnout and new_burnout != "low":
            if not _is_cooled(db, "burnout_transition", "staff", s.id):
                _log_activity(db, "burnout_risk", "staff", s.id,
                              f"{s.full_name}: burnout {old_burnout}→{new_burnout} ({overdue} overdue)")
                if new_burnout == "high":
                    _notify_admin(db,
                                  f"Staff burnout HIGH: {s.full_name}",
                                  f"{overdue} overdue tasks",
                                  severity="critical", category="burnout")
                    _trigger_ai_scan("chro", "staff", s.id)
                _touch_cooldown(db, "burnout_transition", "staff", s.id)
                flagged += 1

    return {"checked": len(talents) + len(staff), "flagged": flagged}


def recalc_revenue_forecast(db: Session) -> dict:
    """Update cached SystemMetrics singleton with forecast"""
    from ..models import Client, Talent, InternalStaff, SystemMetrics
    now = datetime.utcnow()
    clients = db.query(Client).filter(Client.status == "active").all()
    talents = db.query(Talent).filter(Talent.status == "active").all()
    staff = db.query(InternalStaff).filter(InternalStaff.status == "active").all()

    current_mrr = sum(c.mrr or 0 for c in clients)
    at_risk_mrr = sum(c.mrr or 0 for c in clients if c.churn_risk == "high")
    forecast_30d = current_mrr - (at_risk_mrr * 0.5)

    # Growth capacity: unused hours × rate × 4 weeks
    growth = 0.0
    for v in talents:
        cap = v.weekly_capacity_hours or 40
        rate = v.hourly_rate or 0
        # Cannot compute assigned hours without querying assignments per VA — approximate
        growth += max(0, cap * 0.2) * rate * 4  # assume 20% headroom

    total_clients = len(clients)
    at_risk_clients = sum(1 for c in clients if c.at_risk)
    critical_clients = sum(1 for c in clients if (c.health_score or 100) < 40)
    burnout_talent = sum(1 for v in talents if v.burnout_risk in ("medium", "high"))
    burnout_staff = sum(1 for s in staff if s.burnout_risk in ("medium", "high"))
    avg_score = sum(v.overall_score or 0 for v in talents) / max(len(talents), 1)
    avg_health = sum(c.health_score or 0 for c in clients) / max(len(clients), 1)

    row = db.query(SystemMetrics).filter(SystemMetrics.id == 1).first()
    if not row:
        row = SystemMetrics(id=1)
        db.add(row)
    row.current_mrr = round(current_mrr, 2)
    row.at_risk_mrr = round(at_risk_mrr, 2)
    row.forecast_30d = round(forecast_30d, 2)
    row.growth_capacity_gbp = round(growth, 2)
    row.total_clients = total_clients
    row.at_risk_clients = at_risk_clients
    row.critical_clients = critical_clients
    row.total_talent = len(talents)
    row.burnout_talent = burnout_talent
    row.total_staff = len(staff)
    row.burnout_staff = burnout_staff
    row.avg_talent_score = round(avg_score, 1)
    row.avg_client_health = round(avg_health, 1)
    row.updated_at = now
    return {"checked": 1, "flagged": 1}


def run_hourly_scoring_jobs():
    """All Turn C scoring jobs — runs once per hour"""
    _run_job("client_health", recalc_client_health)
    _run_job("burnout_scan", scan_burnout)
    _run_job("revenue_forecast", recalc_revenue_forecast)
