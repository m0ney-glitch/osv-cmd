from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session
from sqlalchemy import func as sf
from typing import Optional
from datetime import datetime
from pydantic import BaseModel
from ..database import get_db
from ..models import User, Client, Talent, Task, Ticket, Lead, Expense, AIDecision, AutopilotLog, Simulation, AIActivity, AIConversation, AIBriefing
from ..services import ask_exec, gen_suggestions, daily_briefing, autopilot_execute, global_intelligence, enhanced_simulation, run_ai_cycle, call_ai, EXECUTIVES
from .deps import _auth, _metrics

router = APIRouter(tags=["ai"])


class AIChat(BaseModel):
    message: str; executive: Optional[str] = "ceo"

class SimIn(BaseModel):
    scenario: Optional[str] = "moderate"; months: Optional[int] = 12; custom_params: Optional[dict] = {}


@router.post("/ai/chat")
async def ai_chat(d: AIChat, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import InternalStaff, Team
    import re
    m = _metrics(db)
    # Build rich context including staff, teams, leads, and at-risk clients
    staff_count = db.query(InternalStaff).filter(InternalStaff.status == "active").count()
    staff_list = [f"{s.full_name} ({s.role or 'Staff'}, {s.department or '—'})" for s in db.query(InternalStaff).filter(InternalStaff.status == "active").limit(20)]
    talent_list = [f"{t.full_name} ({t.role or 'VA'}, {t.location_country or '—'})" for t in db.query(Talent).filter(Talent.status == "active").limit(20)]
    client_list = [f"{c.name} ({c.industry or '—'}, £{c.mrr or 0:.0f}/mo)" for c in db.query(Client).filter(Client.status == "active").limit(20)]
    teams = [f"{t.name}" for t in db.query(Team).limit(15)]
    pending_tasks = db.query(Task).filter(Task.status == "pending").count()
    open_tickets = db.query(Ticket).filter(Ticket.status.notin_(["resolved","closed"])).count()
    new_leads = db.query(Lead).filter(Lead.status == "new").count()
    at_risk = db.query(Client).filter(Client.at_risk == True).count()

    ctx = f"""LIVE BUSINESS DATA:
Financial: MRR £{m['mrr']:,.0f}, Margin {m['margin']:.0f}%, Talent Cost £{m['tcost']:,.0f}
Operations: {m['clients']} active clients, {m['talent']} active talent, {staff_count} internal staff
Workload: {pending_tasks} pending tasks, {open_tickets} open tickets, {at_risk} at-risk clients, {new_leads} new leads

INTERNAL STAFF ({staff_count}):
{chr(10).join('- ' + s for s in staff_list) if staff_list else '(none yet)'}

TALENT ROSTER ({m['talent']}):
{chr(10).join('- ' + t for t in talent_list) if talent_list else '(none yet)'}

CLIENTS ({m['clients']}):
{chr(10).join('- ' + c for c in client_list) if client_list else '(none yet)'}

TEAMS:
{chr(10).join('- ' + t for t in teams) if teams else '(none yet)'}"""
    resp = await ask_exec(d.executive, d.message, ctx)
    # Strip common self-identification prefixes the model adds despite instructions
    resp = re.sub(r"^(As (the |an? )?(AI |OSV-)?[A-Z]{2,5}[,:]?\s*)", "", resp.strip(), flags=re.IGNORECASE)
    resp = re.sub(r"^(AI\s+){2,}", "AI ", resp)  # collapse "AI AI AI" → "AI"
    db.add(AIDecision(executive=d.executive, action="chat", rationale=resp[:500], decision_data={"q": d.message[:200]}))
    db.commit()
    ex = EXECUTIVES.get(d.executive, {})
    return {"executive": d.executive, "name": ex.get("name", "AI"), "icon": ex.get("icon", "AI"), "response": resp}


@router.get("/ai/suggestions")
async def get_sugg(db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = _metrics(db)
    inds = list(set(c.industry for c in db.query(Client).filter(Client.status == "active") if c.industry))
    return await gen_suggestions({**m, "leads": db.query(Lead).count(),
        "tasks_done": db.query(Task).filter(Task.status == "completed").count(), "industries": inds[:5]})


@router.get("/ai/briefing")
async def get_briefing(db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = _metrics(db)
    top = db.query(Talent).filter(Talent.status == "active").order_by(Talent.overall_score.desc()).first()
    low = db.query(Talent).filter(Talent.status == "active").order_by(Talent.overall_score.asc()).first()
    return {"briefing": await daily_briefing({
        "mrr": m["mrr"], "clients": m["clients"], "tickets": m["tickets"],
        "sla": db.query(Ticket).filter(Ticket.sla_breached == True).count(),
        "tasks": db.query(Task).filter(Task.status == "pending").count(),
        "leads": db.query(Lead).count(), "util": 72, "margin": m["margin"],
        "risk": db.query(Client).filter(Client.at_risk == True).count(),
        "top": top.full_name if top else "", "low": low.full_name if low else "",
    })}


@router.get("/ai/executives")
def list_execs(u: User = Depends(_auth)):
    return [{"key": k, "name": v["name"], "title": v["title"], "icon": v["icon"]} for k, v in EXECUTIVES.items()]


@router.get("/ai/decisions")
def ai_decs(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": d.id, "executive": d.executive, "action": d.action, "rationale": d.rationale,
             "status": d.status, "created_at": d.created_at.isoformat() if d.created_at else None}
            for d in db.query(AIDecision).order_by(AIDecision.created_at.desc()).limit(50)]


@router.get("/ai/activity")
def ai_act(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": a.id, "executive": a.executive, "action_type": a.action_type, "summary": a.summary,
             "detail": a.detail, "confidence": a.confidence, "executed": a.executed,
             "created_at": a.created_at.isoformat() if a.created_at else None}
            for a in db.query(AIActivity).order_by(AIActivity.created_at.desc()).limit(50)]


@router.get("/ai/status")
async def ai_status(db: Session = Depends(get_db), u: User = Depends(_auth)):
    recent = db.query(AIActivity).order_by(AIActivity.created_at.desc()).limit(10).all()
    suggestions = [{"exec": a.executive.upper(), "msg": a.summary,
                    "type": "critical" if a.action_type == "alert" else "action" if a.action_type == "decision" else "opportunity" if a.action_type == "scaling_idea" else "info"}
                   for a in recent]
    return {"suggestions": suggestions}


@router.post("/autopilot/run")
async def run_autopilot(db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = _metrics(db)
    actions = await autopilot_execute(db, m)
    return {"actions": actions, "count": len(actions), "timestamp": datetime.utcnow().isoformat()}


@router.get("/autopilot/log")
def autopilot_log(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": a.id, "type": a.action_type, "desc": a.description, "exec": a.executive,
             "result": a.result, "created_at": a.created_at.isoformat() if a.created_at else None}
            for a in db.query(AutopilotLog).order_by(AutopilotLog.created_at.desc()).limit(50)]


@router.post("/simulation/run")
async def sim_run(d: SimIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = _metrics(db)
    expenses = float(db.query(sf.coalesce(sf.sum(Expense.amount), 0)).scalar())
    pipeline = float(db.query(sf.coalesce(sf.sum(Lead.estimated_mrr), 0)).filter(Lead.status.in_(["new", "contacted", "qualified", "proposal"])).scalar())
    inds = list(set(c.industry for c in db.query(Client).filter(Client.status == "active") if c.industry))
    r = await enhanced_simulation({
        "mrr": m["mrr"], "clients": m["clients"], "talent": m["talent"], "margin": m["margin"],
        "avg_mrr": m["mrr"] / m["clients"] if m["clients"] else 5000, "tcost": m["tcost"],
        "expenses": expenses, "pipeline": pipeline, "leads": db.query(Lead).count(), "industries": inds[:5],
    }, d.months, d.scenario, d.custom_params or {})
    db.add(Simulation(name=f"{d.scenario.title()} {d.months}mo", scenario=d.scenario, months_ahead=d.months,
                      input_data={"mrr": m["mrr"], "clients": m["clients"]}, projections=r.get("months"), ai_narrative=r.get("narrative")))
    db.commit()
    return r


@router.get("/simulation/history")
def sim_hist(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": s.id, "name": s.name, "scenario": s.scenario, "months": s.months_ahead,
             "created_at": s.created_at.isoformat() if s.created_at else None}
            for s in db.query(Simulation).order_by(Simulation.created_at.desc()).limit(20)]


@router.get("/intelligence")
async def get_intelligence(db: Session = Depends(get_db), u: User = Depends(_auth)):
    m = _metrics(db)
    return await global_intelligence(m)


@router.post("/ai/cycle")
async def ai_full_cycle(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return await run_ai_cycle(db)


@router.post("/ai/conversation/save")
async def save_conv(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    c = AIConversation(executive=body.get("executive", "ceo"), messages=body.get("messages", []),
                       title=body.get("title", "Untitled"), saved=True)
    db.add(c); db.commit()
    return {"ok": True, "id": c.id}


@router.get("/ai/conversations")
def list_convs(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": c.id, "executive": c.executive, "title": c.title,
             "created_at": c.created_at.isoformat() if c.created_at else None}
            for c in db.query(AIConversation).filter(AIConversation.saved == True).order_by(AIConversation.created_at.desc()).limit(50)]


@router.get("/ai/conversations/{cid}")
def get_ai_conv(cid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(AIConversation).filter(AIConversation.id == cid).first()
    if not c: raise HTTPException(404)
    return {"id": c.id, "executive": c.executive, "title": c.title, "messages": c.messages,
            "created_at": c.created_at.isoformat() if c.created_at else None}


@router.delete("/ai/conversations/{cid}", status_code=204)
def delete_ai_conv(cid: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(AIConversation).filter(AIConversation.id == cid).first()
    if not c: raise HTTPException(404)
    db.delete(c); db.commit()


@router.post("/generate/{doc_type}")
async def generate_document(doc_type: str, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    body = await req.json()
    context = body.get("context", "")
    m = _metrics(db)
    prompts = {
        "proposal": f"Generate a professional client proposal for Offshore Virtual. Context: {context}. Current MRR: £{m['mrr']:,.0f}, {m['clients']} clients, {m['talent']} talent.",
        "contract": f"Generate a service agreement template for Offshore Virtual. Context: {context}.",
        "onboarding_plan": f"Generate a 30-day client onboarding plan for Offshore Virtual. Context: {context}.",
        "job_description": f"Generate a VA job description for Offshore Virtual. Context: {context}.",
        "sop": f"Generate a detailed SOP for Offshore Virtual. Context: {context}.",
        "kpi_framework": f"Generate a KPI framework for a client of Offshore Virtual. Context: {context}.",
        "sla_template": f"Generate an SLA template for Offshore Virtual. Context: {context}.",
        "cold_email": f"Generate a cold outreach email from Offshore Virtual. Context: {context}.",
        "follow_up_email": f"Generate a follow-up email for Offshore Virtual. Context: {context}.",
        "client_update_email": f"Generate a professional client update email from Offshore Virtual. Context: {context}.",
        "welcome_email": f"Generate a welcome email for a new client of Offshore Virtual. Context: {context}.",
        "invoice_email": f"Generate a professional invoice cover email from Offshore Virtual. Context: {context}.",
    }
    prompt = prompts.get(doc_type)
    if not prompt: raise HTTPException(400, f"Unknown type: {doc_type}. Use: {', '.join(prompts.keys())}")
    result = await call_ai(prompt, system="You are a senior business consultant. Generate professional, actionable documents. Use UK English.", temp=0.4, max_tok=3000)
    return {"type": doc_type, "content": result}


@router.websocket("/ws")
async def ws(ws: WebSocket):
    await ws.accept()
    try:
        while True: await ws.receive_text()
    except WebSocketDisconnect: pass


# ═══════════ DASHBOARD AI CARDS ═══════════

@router.get("/ai/dashboard-csuite")
async def dashboard_csuite(db: Session = Depends(get_db), u: User = Depends(_auth)):
    """C-Suite latest suggestions for dashboard card"""
    from ..models import InternalStaff
    m = _metrics(db)
    inds = list(set(c.industry for c in db.query(Client).filter(Client.status == "active") if c.industry))
    staff_count = db.query(InternalStaff).filter(InternalStaff.status == "active").count()
    pending = db.query(Task).filter(Task.status == "pending").count()
    at_risk = db.query(Client).filter(Client.at_risk == True).count()
    new_leads = db.query(Lead).filter(Lead.status == "new").count()
    from ..services import call_ai, _pj, EXECUTIVES
    r = _pj(await call_ai(f"""You are the AI C-Suite board of Offshore Virtual. Review live metrics and give the CEO (Rashaad) 3-5 urgent executive announcements — decisions, warnings, or opportunities that demand attention RIGHT NOW.

LIVE DATA: MRR £{m['mrr']:,.0f} | {m['clients']} clients | {m['talent']} talent | {staff_count} internal staff | Margin {m['margin']:.0f}% | {m['tickets']} open tickets | {m.get('sla_breaches',0)} SLA breaches | {pending} pending tasks | {at_risk} at-risk clients | {new_leads} new leads | Industries: {', '.join(inds[:5]) or 'Various'}

Return ONLY JSON array. Each item: {{"exec":"ceo/coo/cfo/cmo/cro/cto/chro","icon":"AI","title":"Short headline","body":"2-3 sentence actionable insight","priority":"critical/high/medium","type":"decision/warning/opportunity"}}
Be specific. Reference real metrics. No fluff.""", system="You are a board of AI executives. Be decisive, data-driven, and specific.", temp=0.7, max_tok=2000))
    return r if isinstance(r, list) else []


@router.get("/ai/dashboard-helper")
async def dashboard_helper(db: Session = Depends(get_db), u: User = Depends(_auth)):
    """AI Helper — real-world intelligence: geopolitical, economic, market trends"""
    m = _metrics(db)
    inds = list(set(c.industry for c in db.query(Client).filter(Client.status == "active") if c.industry))
    talent_countries = list(set(t.location_country for t in db.query(Talent).filter(Talent.status == "active") if t.location_country))
    client_countries = list(set(c.location_country for c in db.query(Client).filter(Client.status == "active") if c.location_country))
    from ..services import call_ai, _pj, web_search

    # Gather real-world context via web search
    search_context = ""
    try:
        queries = [
            "global outsourcing industry trends 2025 2026",
            f"economic outlook {' '.join(talent_countries[:3]) if talent_countries else 'Philippines South Africa'} remote work",
            "UK business services market trends",
            "geopolitical risks affecting offshore staffing"
        ]
        results = []
        for q in queries:
            r = await web_search(q)
            if r and "[" not in r[:5]:
                results.append(r)
        search_context = "\n\n".join(results)
    except:
        search_context = "Web search unavailable — use general knowledge."

    r = _pj(await call_ai(f"""You are a real-time business intelligence analyst for Offshore Virtual (UK-based remote staffing company).

COMPANY CONTEXT:
- MRR: £{m['mrr']:,.0f} | {m['clients']} clients | {m['talent']} talent
- Client industries: {', '.join(inds[:5]) or 'Various'}
- Talent locations: {', '.join(talent_countries[:5]) or 'Global'}
- Client locations: {', '.join(client_countries[:5]) or 'UK'}

REAL-WORLD RESEARCH:
{search_context[:3000]}

Analyse this and return 4-6 intelligence items covering:
- Geopolitical events affecting operations or talent markets
- Economic indicators (FX rates, inflation, labour costs) relevant to offshore staffing
- Market trends and competitive landscape
- Opportunities Offshore Virtual should act on NOW
- Risks and things to watch out for

Return ONLY JSON array. Each: {{"category":"geopolitical/economic/market/opportunity/risk","icon":"emoji","title":"Headline","body":"2-3 sentence insight with specific data/numbers where possible","impact":"high/medium/low","action":"What Rashaad should do about it"}}
Be specific. Use real data. No generic advice.""", system="You are a global intelligence analyst specialising in outsourcing, remote work, and emerging markets. Use web search data to give specific, timely insights.", temp=0.5, max_tok=2500, enable_search=True))
    return r if isinstance(r, list) else []


@router.post("/ai/dashboard-save")
async def save_dashboard_item(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Save a dashboard AI insight as a briefing"""
    body = await req.json()
    b = AIBriefing(
        briefing_type=body.get("source", "csuite"),
        content=f"**{body.get('title','')}**\n\n{body.get('body','')}",
        alerts=[body.get("title", "")],
        opportunities=[body.get("action", "")] if body.get("action") else [],
    )
    db.add(b); db.commit(); db.refresh(b)
    return {"id": b.id, "ok": True}


# ─── AI C-Suite Scan Endpoints (Turn C.2) ─────────────────────────

from ..automation.ai_scans import run_persona_scan, run_ceo_scan


@router.post("/ai/coo/scan")
def ai_coo_scan(force: bool = True, u: User = Depends(_auth)):
    return run_persona_scan("coo", force=force)


@router.post("/ai/chro/scan")
def ai_chro_scan(force: bool = True, u: User = Depends(_auth)):
    return run_persona_scan("chro", force=force)


@router.post("/ai/cro/scan")
def ai_cro_scan(force: bool = True, u: User = Depends(_auth)):
    return run_persona_scan("cro", force=force)


@router.post("/ai/cto/scan")
def ai_cto_scan(force: bool = True, u: User = Depends(_auth)):
    return run_persona_scan("cto", force=force)


@router.post("/ai/cfo/scan")
def ai_cfo_scan(force: bool = True, u: User = Depends(_auth)):
    return run_persona_scan("cfo", force=force)


@router.post("/ai/cmo/scan")
def ai_cmo_scan(force: bool = True, u: User = Depends(_auth)):
    return run_persona_scan("cmo", force=force)


@router.post("/ai/ceo/scan")
def ai_ceo_scan(force: bool = True, u: User = Depends(_auth)):
    return run_ceo_scan(force=force)


@router.get("/ai/scan-status")
def ai_scan_status(u: User = Depends(_auth)):
    """Quick health check — is DeepSeek available?"""
    from ..config import settings
    return {
        "deepseek_configured": bool(settings.DEEPSEEK_API_KEY),
        "scan_cooldown_hours": 4,
        "personas": ["coo", "chro", "cro", "cto", "cfo", "cmo", "ceo"],
    }
