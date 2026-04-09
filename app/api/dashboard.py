from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import func as sf
from ..database import get_db
from ..models import User, Client, Talent, Task, Ticket, Lead, Expense, AutopilotLog, Notification, InternalStaff
from .deps import _auth, _metrics

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = _metrics(db)
    ac = m["clients"]; mrr = m["mrr"]; at = m["talent"]; tcost = m["tcost"]; margin = m["margin"]
    ot = m["tickets"]; pt = db.query(Task).filter(Task.status == "pending").count()
    ct = db.query(Task).filter(Task.status == "completed").count()
    active_staff = db.query(InternalStaff).filter(InternalStaff.status == "active").count()
    tl = db.query(Lead).count(); nl = db.query(Lead).filter(Lead.status == "new").count()
    sla_b = db.query(Ticket).filter(Ticket.sla_breached == True).count()
    ar = db.query(Client).filter(Client.at_risk == True).count()
    avg_csat = float(db.query(sf.avg(Client.csat_score)).filter(Client.status == "active").scalar() or 0)
    avg_tscore = float(db.query(sf.avg(Talent.overall_score)).filter(Talent.status == "active").scalar() or 0)
    avg_util = float(db.query(sf.avg(Talent.current_utilization)).filter(Talent.status == "active").scalar() or 0)
    pipeline = float(db.query(sf.coalesce(sf.sum(Lead.estimated_mrr), 0)).filter(Lead.status.in_(["new", "contacted", "qualified", "proposal"])).scalar())
    expenses = float(db.query(sf.coalesce(sf.sum(Expense.amount), 0)).scalar())
    net = mrr - tcost - expenses
    net_m = (net / mrr * 100) if mrr else 0

    alerts = []
    for c in db.query(Client).filter(Client.at_risk == True):
        alerts.append({"sev": "warning", "title": f"{c.name} at risk", "detail": str(c.risk_factors or "")})
    for t in db.query(Talent).filter(Talent.overall_score < 60):
        alerts.append({"sev": "warning", "title": f"{t.full_name} low score", "detail": f"{t.overall_score}/100"})
    crit = db.query(Ticket).filter(Ticket.priority == "critical", Ticket.status.notin_(["resolved", "closed"])).count()
    if crit:
        alerts.append({"sev": "critical", "title": f"{crit} critical tickets", "detail": "Immediate attention"})
    if sla_b:
        alerts.append({"sev": "critical", "title": f"{sla_b} SLA breaches", "detail": "Client trust at risk"})

    activity = []
    for t in db.query(Task).order_by(Task.updated_at.desc().nullslast()).limit(6):
        activity.append({"msg": f"Task: {t.title} [{t.status}]", "ts": (t.updated_at or t.created_at).isoformat() if (t.updated_at or t.created_at) else ""})
    for t in db.query(Ticket).order_by(Ticket.created_at.desc()).limit(6):
        activity.append({"msg": f"{t.ref_code}: {t.title}", "ts": t.created_at.isoformat() if t.created_at else ""})
    for a in db.query(AutopilotLog).order_by(AutopilotLog.created_at.desc()).limit(4):
        activity.append({"msg": f"🤖 {a.executive.upper()}: {a.description}", "ts": a.created_at.isoformat() if a.created_at else ""})
    activity.sort(key=lambda x: x["ts"], reverse=True)

    industries, depts = {}, {}
    for c in db.query(Client).filter(Client.status == "active"):
        industries[c.industry or "Other"] = industries.get(c.industry or "Other", 0) + 1
    for t in db.query(Talent).filter(Talent.status == "active"):
        d = t.department or "General"
        depts[d] = depts.get(d, 0) + 1

    lead_pipeline = {}
    for l in db.query(Lead):
        lead_pipeline[l.status] = lead_pipeline.get(l.status, 0) + 1

    task_status = {}
    for t in db.query(Task):
        task_status[t.status] = task_status.get(t.status, 0) + 1

    ticket_pri = {}
    for t in db.query(Ticket).filter(Ticket.status.notin_(["resolved", "closed"])):
        ticket_pri[t.priority] = ticket_pri.get(t.priority, 0) + 1

    talent_geo = {}
    for t in db.query(Talent).filter(Talent.status == "active"):
        co = t.location_country or "Unknown"
        talent_geo[co] = talent_geo.get(co, 0) + 1

    workload = []
    for t in db.query(Talent).filter(Talent.status == "active").order_by(Talent.current_utilization.desc()).limit(8):
        tc = db.query(Task).filter(Task.talent_id == t.id, Task.status.notin_(["completed"])).count()
        workload.append({"name": t.full_name, "tasks": tc, "util": round(t.current_utilization or 0)})

    return {
        "kpis": {
            "mrr": mrr, "arr": mrr * 12, "active_clients": ac, "total_clients": db.query(Client).count(),
            "active_talent": at, "open_tickets": ot, "pending_tasks": pt, "completed_tasks": ct,
            "active_staff": active_staff,
            "total_leads": tl, "new_leads": nl, "gross_margin": round(margin, 1), "net_margin": round(net_m, 1),
            "talent_cost": tcost, "expenses": expenses, "net_profit": net, "sla_breaches": sla_b, "at_risk": ar,
            "avg_csat": round(avg_csat, 1), "avg_talent_score": round(avg_tscore, 1),
            "avg_utilization": round(avg_util, 1), "pipeline_value": pipeline,
            "avg_mrr": round(mrr / ac, 0) if ac else 0, "gross_profit": mrr - tcost,
        },
        "alerts": alerts, "activity": activity[:12], "industries": industries,
        "depts": depts, "lead_pipeline": lead_pipeline,
        "task_status": task_status, "ticket_pri": ticket_pri, "talent_geo": talent_geo,
        "workload": workload, "autopilot": u.autopilot_enabled,
    }


@router.get("/notifications")
def get_notifs(unread: bool = False, category: str = None, limit: int = 50,
               db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(Notification).filter(Notification.target_type == "admin")
    if unread:
        q = q.filter(Notification.read == False)
    if category:
        q = q.filter(Notification.category == category)
    return [{"id": n.id, "title": n.title, "message": n.message,
             "severity": n.severity, "category": n.category, "read": n.read,
             "created_at": n.created_at.isoformat() if n.created_at else None}
            for n in q.order_by(Notification.created_at.desc()).limit(limit)]


@router.get("/notifications/unread")
def unread(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return {"count": db.query(Notification).filter(Notification.target_type == "admin", Notification.read == False).count()}


@router.post("/notifications/{nid}/read")
def read_n(nid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    n = db.query(Notification).filter(Notification.id == nid).first()
    if n:
        n.read = True
        db.commit()
    return {"ok": True}


@router.post("/notifications/read-all")
def read_all(db: Session = Depends(get_db), u: User = Depends(_auth)):
    db.query(Notification).filter(Notification.target_type == "admin", Notification.read == False).update({"read": True})
    db.commit()
    return {"ok": True}


@router.delete("/notifications/clear-read")
def clear_read(db: Session = Depends(get_db), u: User = Depends(_auth)):
    db.query(Notification).filter(Notification.target_type == "admin", Notification.read == True).delete()
    db.commit()
    return {"ok": True}


@router.delete("/notifications/clear-all")
def clear_all(db: Session = Depends(get_db), u: User = Depends(_auth)):
    db.query(Notification).filter(Notification.target_type == "admin").delete()
    db.commit()
    return {"ok": True}


@router.delete("/notifications/{nid}")
def del_n(nid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    n = db.query(Notification).filter(Notification.id == nid).first()
    if n:
        db.delete(n); db.commit()
    return {"ok": True}
