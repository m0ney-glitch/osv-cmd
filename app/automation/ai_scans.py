"""
OSV AI C-Suite Scan Module — Turn C.2

Each persona scans its domain, sends data to DeepSeek with a structured prompt,
parses the response into AIAction rows. Graceful fallback to rule-based summary
if DeepSeek is unavailable.
"""
import asyncio
import json
from datetime import datetime, timedelta
from sqlalchemy.orm import Session
from ..database import SessionLocal
from ..models import (
    Client, Talent, InternalStaff, Task, Ticket, TalentAssignment,
    AIAction, ActivityLog, Notification, AutomationCooldown, SystemMetrics,
)
from ..services import call_ai, _pj


SCAN_COOLDOWN_HOURS = 4


# ─── Helpers ─────────────────────────────────────

def _is_scan_cooled(db: Session, persona: str, entity_type: str = "global", entity_id: int = 0) -> bool:
    cutoff = datetime.utcnow() - timedelta(hours=SCAN_COOLDOWN_HOURS)
    rule = f"ai_scan_{persona}"
    existing = db.query(AutomationCooldown).filter(
        AutomationCooldown.rule_name == rule,
        AutomationCooldown.entity_type == entity_type,
        AutomationCooldown.entity_id == entity_id,
        AutomationCooldown.last_triggered > cutoff,
    ).first()
    return existing is not None


def _touch_scan_cooldown(db: Session, persona: str, entity_type: str = "global", entity_id: int = 0):
    rule = f"ai_scan_{persona}"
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


def _log(db: Session, action: str, detail: str, entity_type: str = "ai_scan", entity_id: int = None):
    db.add(ActivityLog(
        actor_type="ai", actor_name="C-Suite",
        action=action, entity_type=entity_type,
        entity_id=entity_id, detail=detail[:1000] if detail else None,
    ))


def _save_action(db: Session, action_type: str, target_type: str, target_id: int,
                 reason: str, payload: dict, source_rule: str):
    """Save an AIAction with validation that target exists"""
    # Validate target exists to avoid hallucinated IDs
    if target_type == "client" and target_id:
        if not db.query(Client).filter(Client.id == target_id).first():
            return None
    elif target_type == "talent" and target_id:
        if not db.query(Talent).filter(Talent.id == target_id).first():
            return None
    elif target_type == "task" and target_id:
        if not db.query(Task).filter(Task.id == target_id).first():
            return None
    a = AIAction(
        action_type=action_type, target_type=target_type, target_id=target_id,
        payload=payload or {}, reason=reason or "", source_rule=source_rule,
        status="proposed",
    )
    db.add(a)
    return a


def _run_async_safe(coro):
    """Run an async coroutine from sync code by spinning up a temp event loop"""
    try:
        loop = asyncio.new_event_loop()
        result = loop.run_until_complete(coro)
        loop.close()
        return result
    except Exception as e:
        return f"⚠️ AI Error: {str(e)}"


# ─── Data snapshot helpers ─────────────────────────────────────

def _snapshot_coo(db: Session) -> dict:
    """COO sees: tasks, ticket load, capacity"""
    now = datetime.utcnow()
    overdue = db.query(Task).filter(
        Task.due_date.isnot(None),
        Task.due_date < now,
        Task.status != "completed",
    ).all()
    open_tickets = db.query(Ticket).filter(Ticket.status.notin_(["resolved", "closed"])).all()
    talents = db.query(Talent).filter(Talent.status == "active").all()
    return {
        "overdue_tasks": [
            {"id": t.id, "title": t.title, "talent_id": t.talent_id,
             "days_overdue": (now - t.due_date).days}
            for t in overdue[:20]
        ],
        "overdue_count": len(overdue),
        "open_tickets": [
            {"id": t.id, "ref": t.ref_code, "title": t.title, "priority": t.priority,
             "client_id": t.client_id, "sla_breached": bool(t.sla_breached)}
            for t in open_tickets[:20]
        ],
        "open_ticket_count": len(open_tickets),
        "talent_capacity": [
            {"id": v.id, "name": v.full_name,
             "burnout": v.burnout_risk or "low",
             "score": v.overall_score or 0}
            for v in talents
        ],
    }


def _snapshot_chro(db: Session) -> dict:
    """CHRO sees: talent + staff with scores, burnout, churn"""
    talents = db.query(Talent).filter(Talent.status == "active").all()
    staff = db.query(InternalStaff).filter(InternalStaff.status == "active").all()
    return {
        "talent": [
            {"id": v.id, "name": v.full_name, "role": v.role,
             "score": v.overall_score or 0,
             "burnout": v.burnout_risk or "low",
             "churn": v.churn_risk or "low",
             "capacity_h": v.weekly_capacity_hours or 40}
            for v in talents
        ],
        "staff": [
            {"id": s.id, "name": s.full_name, "role": s.role,
             "burnout": s.burnout_risk or "low",
             "churn": s.churn_risk or "low"}
            for s in staff
        ],
    }


def _snapshot_cro(db: Session) -> dict:
    """CRO sees: clients with health, MRR, churn risk, recent tickets"""
    clients = db.query(Client).filter(Client.status == "active").all()
    return {
        "clients": [
            {"id": c.id, "name": c.name, "mrr": c.mrr or 0,
             "health": c.health_score or 0,
             "at_risk": bool(c.at_risk),
             "churn": c.churn_risk or "low",
             "csat": c.csat_score or 0,
             "risk_factors": c.risk_factors or []}
            for c in clients
        ],
    }


def _snapshot_cto(db: Session) -> dict:
    """CTO sees: automation runs, errors, system metrics"""
    from ..models import AutomationRun
    recent = db.query(AutomationRun).order_by(AutomationRun.started_at.desc()).limit(50).all()
    metrics = db.query(SystemMetrics).first()
    return {
        "recent_runs": [
            {"job": r.job_name, "status": r.status, "checked": r.items_checked or 0,
             "flagged": r.items_flagged or 0, "error": r.error}
            for r in recent
        ],
        "error_count": sum(1 for r in recent if r.status == "error"),
        "metrics": {
            "total_clients": metrics.total_clients if metrics else 0,
            "total_talent": metrics.total_talent if metrics else 0,
        } if metrics else {},
    }


def _snapshot_cfo(db: Session) -> dict:
    """CFO sees: revenue, MRR breakdown, at-risk MRR"""
    metrics = db.query(SystemMetrics).first()
    clients = db.query(Client).filter(Client.status == "active").all()
    return {
        "current_mrr": metrics.current_mrr if metrics else 0,
        "at_risk_mrr": metrics.at_risk_mrr if metrics else 0,
        "forecast_30d": metrics.forecast_30d if metrics else 0,
        "growth_capacity_gbp": metrics.growth_capacity_gbp if metrics else 0,
        "top_clients_by_mrr": [
            {"name": c.name, "mrr": c.mrr or 0, "health": c.health_score or 0,
             "churn": c.churn_risk or "low"}
            for c in sorted(clients, key=lambda x: -(x.mrr or 0))[:10]
        ],
    }


def _snapshot_cmo(db: Session) -> dict:
    """CMO sees: client mix, growth, lead pipeline"""
    from ..models import Lead
    clients = db.query(Client).filter(Client.status == "active").all()
    try:
        leads = db.query(Lead).all()
    except Exception:
        leads = []
    return {
        "active_clients": len(clients),
        "industries": {},  # could be enriched
        "lead_count": len(leads),
        "client_mix": [
            {"name": c.name, "industry": getattr(c, 'industry', None), "mrr": c.mrr or 0}
            for c in clients
        ],
    }


# ─── Persona prompt + scan logic ─────────────────────────────────────

PROMPTS = {
    "coo": """You are the AI COO of OSV (an offshore staffing firm). Review this operational snapshot and produce 1-5 specific actionable recommendations. Focus on bottlenecks, reassignments, and throughput.

DATA:
{data}

Respond ONLY with valid JSON in this exact format:
{{
  "recommendations": [
    {{
      "action_type": "reassign_task" | "escalate_ticket" | "rebalance_capacity" | "operational_review",
      "target_type": "task" | "ticket" | "talent" | "global",
      "target_id": <integer or 0 if global>,
      "reason": "<one-sentence why>",
      "priority": "high" | "medium" | "low"
    }}
  ],
  "brief": "<2-3 sentence operational summary>"
}}

Use ONLY IDs from the data. Do not invent IDs.""",

    "chro": """You are the AI CHRO of OSV. Review this people snapshot and produce 1-5 recommendations on burnout, churn risk, hiring needs, or performance interventions.

DATA:
{data}

Respond ONLY with valid JSON:
{{
  "recommendations": [
    {{
      "action_type": "intervene_burnout" | "performance_review" | "hire_recommendation" | "promote" | "training",
      "target_type": "talent" | "staff" | "global",
      "target_id": <integer or 0>,
      "reason": "<one sentence>",
      "priority": "high" | "medium" | "low"
    }}
  ],
  "brief": "<2-3 sentence people summary>"
}}

Use ONLY IDs from the data.""",

    "cro": """You are the AI CRO of OSV. Review this client snapshot and produce 1-5 retention or upsell recommendations. Focus on at-risk clients with paying MRR.

DATA:
{data}

Respond ONLY with valid JSON:
{{
  "recommendations": [
    {{
      "action_type": "retention_outreach" | "upsell_opportunity" | "executive_call" | "discount_offer",
      "target_type": "client" | "global",
      "target_id": <integer or 0>,
      "reason": "<one sentence>",
      "priority": "high" | "medium" | "low"
    }}
  ],
  "brief": "<2-3 sentence revenue/retention summary>"
}}

Use ONLY IDs from the data.""",

    "cto": """You are the AI CTO of OSV. Review this system snapshot and produce 1-3 recommendations on automation reliability, errors, or workflow improvements.

DATA:
{data}

Respond ONLY with valid JSON:
{{
  "recommendations": [
    {{
      "action_type": "fix_automation" | "monitor_system" | "improve_workflow",
      "target_type": "global",
      "target_id": 0,
      "reason": "<one sentence>",
      "priority": "high" | "medium" | "low"
    }}
  ],
  "brief": "<2-3 sentence system health summary>"
}}""",

    "cfo": """You are the AI CFO of OSV. Review this financial snapshot and produce 1-3 recommendations on cashflow, margin, or revenue concentration risk.

DATA:
{data}

Respond ONLY with valid JSON:
{{
  "recommendations": [
    {{
      "action_type": "cashflow_alert" | "margin_review" | "concentration_risk",
      "target_type": "client" | "global",
      "target_id": <integer or 0>,
      "reason": "<one sentence>",
      "priority": "high" | "medium" | "low"
    }}
  ],
  "brief": "<2-3 sentence financial summary>"
}}""",

    "cmo": """You are the AI CMO of OSV. Review this growth snapshot and produce 1-3 recommendations on lead generation, positioning, or client acquisition.

DATA:
{data}

Respond ONLY with valid JSON:
{{
  "recommendations": [
    {{
      "action_type": "lead_generation" | "positioning" | "channel_expansion",
      "target_type": "global",
      "target_id": 0,
      "reason": "<one sentence>",
      "priority": "high" | "medium" | "low"
    }}
  ],
  "brief": "<2-3 sentence growth summary>"
}}""",
}


SNAPSHOTS = {
    "coo": _snapshot_coo,
    "chro": _snapshot_chro,
    "cro": _snapshot_cro,
    "cto": _snapshot_cto,
    "cfo": _snapshot_cfo,
    "cmo": _snapshot_cmo,
}


def _rule_fallback(persona: str, snapshot: dict) -> dict:
    """When DeepSeek is unavailable, produce a structured summary from raw data"""
    recs = []
    brief = ""
    if persona == "coo":
        n_overdue = snapshot.get("overdue_count", 0)
        n_tickets = snapshot.get("open_ticket_count", 0)
        brief = f"Operational fallback: {n_overdue} overdue tasks, {n_tickets} open tickets."
        if n_overdue > 5:
            recs.append({"action_type": "operational_review", "target_type": "global", "target_id": 0,
                         "reason": f"{n_overdue} overdue tasks need triage", "priority": "high"})
    elif persona == "chro":
        burnt = [t for t in snapshot.get("talent", []) if t["burnout"] != "low"]
        brief = f"People fallback: {len(burnt)} talent at burnout risk."
        for t in burnt[:3]:
            recs.append({"action_type": "intervene_burnout", "target_type": "talent",
                         "target_id": t["id"], "reason": f"{t['name']} at {t['burnout']} burnout risk",
                         "priority": "high" if t["burnout"] == "high" else "medium"})
    elif persona == "cro":
        at_risk = [c for c in snapshot.get("clients", []) if c["churn"] in ("medium", "high") and c["mrr"] > 0]
        brief = f"Revenue fallback: {len(at_risk)} paying clients at churn risk."
        for c in sorted(at_risk, key=lambda x: -x["mrr"])[:5]:
            recs.append({"action_type": "retention_outreach", "target_type": "client",
                         "target_id": c["id"], "reason": f"{c['name']} £{int(c['mrr'])} MRR at {c['churn']} churn risk",
                         "priority": "high" if c["churn"] == "high" else "medium"})
    elif persona == "cto":
        errs = snapshot.get("error_count", 0)
        brief = f"System fallback: {errs} automation errors in last 50 runs."
        if errs > 0:
            recs.append({"action_type": "fix_automation", "target_type": "global", "target_id": 0,
                         "reason": f"{errs} automation jobs failing", "priority": "high"})
    elif persona == "cfo":
        ar_mrr = snapshot.get("at_risk_mrr", 0)
        cur_mrr = snapshot.get("current_mrr", 0)
        brief = f"Financial fallback: £{int(cur_mrr)} MRR, £{int(ar_mrr)} at risk."
        if ar_mrr > 0 and cur_mrr > 0 and (ar_mrr / cur_mrr) > 0.2:
            recs.append({"action_type": "concentration_risk", "target_type": "global", "target_id": 0,
                         "reason": f"{int(ar_mrr/cur_mrr*100)}% of MRR at churn risk", "priority": "high"})
    elif persona == "cmo":
        n = snapshot.get("active_clients", 0)
        l = snapshot.get("lead_count", 0)
        brief = f"Growth fallback: {n} active clients, {l} leads in pipeline."
    return {"recommendations": recs, "brief": brief}


def run_persona_scan(persona: str, force: bool = False) -> dict:
    """Execute a single persona scan. Returns the result dict."""
    persona = persona.lower()
    if persona not in SNAPSHOTS:
        return {"error": f"Unknown persona: {persona}"}
    db = SessionLocal()
    try:
        # Check cooldown unless forced
        if not force and _is_scan_cooled(db, persona):
            return {"skipped": True, "reason": "cooldown"}

        snapshot = SNAPSHOTS[persona](db)
        prompt = PROMPTS[persona].format(data=json.dumps(snapshot, default=str)[:8000])

        # Try DeepSeek
        ai_response = _run_async_safe(call_ai(
            prompt=prompt,
            system=f"You are the AI {persona.upper()} of OSV. Respond with valid JSON only.",
            temp=0.4,
            max_tok=1500,
        ))

        used_fallback = False
        parsed = None
        if isinstance(ai_response, str) and ai_response.startswith("⚠️"):
            used_fallback = True
        else:
            parsed = _pj(ai_response) if isinstance(ai_response, str) else None
            if not parsed or not isinstance(parsed.get("recommendations"), list):
                used_fallback = True

        if used_fallback:
            parsed = _rule_fallback(persona, snapshot)

        # Save AIActions
        saved_count = 0
        for rec in (parsed.get("recommendations") or [])[:5]:
            if not isinstance(rec, dict): continue
            action = _save_action(
                db,
                action_type=rec.get("action_type", f"{persona}_recommendation")[:50],
                target_type=rec.get("target_type", "global")[:50],
                target_id=int(rec.get("target_id") or 0),
                reason=str(rec.get("reason", ""))[:500],
                payload={"priority": rec.get("priority", "medium")},
                source_rule=f"ai_{persona}_scan{'_fallback' if used_fallback else ''}",
            )
            if action:
                saved_count += 1

        brief = parsed.get("brief", "")
        _log(db, f"{persona}_scan_complete",
             f"{persona.upper()} scan: {saved_count} recommendations. {brief[:200]}")

        # Touch cooldown
        _touch_scan_cooldown(db, persona)
        db.commit()

        return {
            "persona": persona,
            "recommendations_saved": saved_count,
            "brief": brief,
            "fallback": used_fallback,
        }
    except Exception as e:
        db.rollback()
        _log(db, f"{persona}_scan_failed", f"Error: {str(e)[:300]}")
        try:
            db.commit()
        except Exception:
            pass
        return {"error": str(e), "persona": persona}
    finally:
        db.close()


def run_ceo_scan(force: bool = False) -> dict:
    """CEO scan = run all 4 domains (COO/CHRO/CRO/CTO) and synthesize"""
    db = SessionLocal()
    try:
        if not force and _is_scan_cooled(db, "ceo"):
            return {"skipped": True, "reason": "cooldown"}
    finally:
        db.close()

    results = {}
    for p in ["coo", "chro", "cro", "cto"]:
        results[p] = run_persona_scan(p, force=True)  # CEO bypasses domain cooldowns

    # Now synthesize
    db = SessionLocal()
    try:
        synthesis_data = {p: r.get("brief", "") for p, r in results.items()}
        prompt = f"""You are the AI CEO of OSV. Your C-Suite has reported:

COO: {synthesis_data.get('coo', '')}
CHRO: {synthesis_data.get('chro', '')}
CRO: {synthesis_data.get('cro', '')}
CTO: {synthesis_data.get('cto', '')}

Produce ONE strategic brief (3-5 sentences) summarizing the top priorities for the next 24 hours. Be direct and executive-level. No JSON, just prose."""

        ai_response = _run_async_safe(call_ai(
            prompt=prompt,
            system="You are the CEO. Respond with a concise strategic brief.",
            temp=0.5,
            max_tok=500,
        ))

        if isinstance(ai_response, str) and ai_response.startswith("⚠️"):
            ai_response = " | ".join(f"{p.upper()}: {r.get('brief','')}" for p, r in results.items() if r.get("brief"))

        # Save as a strategic recommendation
        _save_action(
            db, action_type="strategic_brief", target_type="global", target_id=0,
            reason=ai_response[:500] if ai_response else "Daily strategic brief",
            payload={"sub_results": {p: r for p, r in results.items()}},
            source_rule="ai_ceo_scan",
        )
        _log(db, "ceo_scan_complete", f"CEO brief: {(ai_response or '')[:300]}")

        # Notify admin
        db.add(Notification(
            target_type="admin", target_id=1,
            title="AI CEO Scan",
            message=(ai_response or "")[:500],
            severity="info", category="ceo_scan",
        ))
        _touch_scan_cooldown(db, "ceo")
        db.commit()

        return {"persona": "ceo", "brief": ai_response, "sub_results": results}
    except Exception as e:
        db.rollback()
        return {"error": str(e), "persona": "ceo"}
    finally:
        db.close()
