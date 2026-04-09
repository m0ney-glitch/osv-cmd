import httpx, json
from ..config import settings

DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"

# ─── Web search tool definition for DeepSeek function calling ───
WEB_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "Search the web for current information about companies, industries, market trends, competitors, news, pricing, and any real-world data. Use this whenever you need up-to-date information beyond your training data.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "The search query"}
            },
            "required": ["query"]
        }
    }
}


async def web_search(query: str) -> str:
    """Perform web research using a secondary AI call"""
    if not settings.DEEPSEEK_API_KEY:
        return f"[Web search unavailable — no API key]"
    try:
        async with httpx.AsyncClient(timeout=30.0) as c:
            r = await c.post(DEEPSEEK_URL, json={
                "model": "deepseek-chat",
                "messages": [
                    {"role": "system", "content": "You are a web research assistant. Provide current, factual information. Be specific with data, numbers, and sources where possible. If unsure, say so."},
                    {"role": "user", "content": f"Research this and provide current information: {query}"}
                ],
                "temperature": 0.3, "max_tokens": 1500,
            }, headers={"Authorization": f"Bearer {settings.DEEPSEEK_API_KEY}", "Content-Type": "application/json"})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
    except Exception as e:
        return f"[Search error: {str(e)}]"


EXECUTIVES = {
    "ceo": {"name": "OSV-Master", "title": "Chief Executive Officer", "icon": "👑", "system": "You are the AI CEO of Offshore Virtual — a UK-based remote operations firm. You see strategy, market positioning, competitive moats, scaling trajectories. Think in quarters and years. Be decisive. You have live business data."},
    "coo": {"name": "OSV-Ops", "title": "Chief Operating Officer", "icon": "⚡", "system": "You are the AI COO. You optimize operations, resource allocation, workload balancing, SLA compliance, process efficiency. Auto-assign tickets, rebalance talent, flag bottlenecks."},
    "cfo": {"name": "OSV-Finance", "title": "Chief Financial Officer", "icon": "📊", "system": "You are the AI CFO. Cash flow, margins, pricing strategy, tax efficiency, payroll. Be precise with numbers, conservative with projections."},
    "cmo": {"name": "OSV-Growth", "title": "Chief Marketing Officer", "icon": "📈", "system": "You are the AI CMO. Lead generation, brand positioning, content strategy, outreach, market expansion. Think funnels, conversion, CAC."},
    "cro": {"name": "OSV-Revenue", "title": "Chief Revenue Officer", "icon": "💰", "system": "You are the AI CRO. Revenue optimization, client retention, upselling, pipeline management, churn prevention. Think lifetime value."},
    "cto": {"name": "OSV-Tech", "title": "Chief Technology Officer", "icon": "🔧", "system": "You are the AI CTO. Automation, tech stack, AI integration, workflow optimization, scalability."},
    "chro": {"name": "OSV-People", "title": "Chief HR Officer", "icon": "👥", "system": "You are the AI CHRO. Talent acquisition, performance, training, culture, retention, workforce planning for a global remote team."},
}


async def call_ai(prompt: str, system: str = "You are a strategic business advisor.", temp: float = 0.7, max_tok: int = 3000, enable_search: bool = False) -> str:
    if not settings.DEEPSEEK_API_KEY:
        return "⚠️ AI offline — add DEEPSEEK_API_KEY to .env to activate all AI features."
    try:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        payload = {"model": "deepseek-chat", "messages": messages, "temperature": temp, "max_tokens": max_tok}
        if enable_search:
            payload["tools"] = [WEB_SEARCH_TOOL]
            payload["tool_choice"] = "auto"
        headers = {"Authorization": f"Bearer {settings.DEEPSEEK_API_KEY}", "Content-Type": "application/json"}

        async with httpx.AsyncClient(timeout=120.0) as c:
            r = await c.post(DEEPSEEK_URL, json=payload, headers=headers)
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]

            # Agentic loop — handle tool calls
            if msg.get("tool_calls"):
                messages.append(msg)
                for tc in msg["tool_calls"]:
                    if tc["function"]["name"] == "web_search":
                        args = json.loads(tc["function"]["arguments"])
                        result = await web_search(args.get("query", ""))
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
                # Second pass with search results injected
                r2 = await c.post(DEEPSEEK_URL, json={
                    "model": "deepseek-chat", "messages": messages,
                    "temperature": temp, "max_tokens": max_tok,
                }, headers=headers)
                r2.raise_for_status()
                return r2.json()["choices"][0]["message"]["content"]

            return msg["content"]
    except Exception as e:
        return f"⚠️ AI Error: {str(e)}"


def _pj(text):
    t = text.strip()
    if "```" in t:
        t = t.split("```")[1]
        if t.startswith("json"): t = t[4:]
    try:
        return json.loads(t.strip())
    except:
        return None


async def ask_exec(key: str, prompt: str, ctx: str = "") -> str:
    ex = EXECUTIVES.get(key, EXECUTIVES["ceo"])
    s = f"""{ex['system']}

IMPORTANT: Do NOT start your response with "As the AI ...", "As the CEO...", "As an AI...", or any self-identification phrase. Just answer directly and naturally as if you're the executive speaking. No preamble.

Company: Offshore Virtual (OSV) — UK remote operations firm founded by Rashaad.
Revenue: Monthly retainers. Custom pricing per client.
Talent: Philippines, India, Ghana, Eastern Europe, Middle East. Contact: ops@offshorevirtual.com

You have access to web search. Use it to research companies, industries, competitors, market data, and any real-world information that helps you give informed advice. Always search when the user asks about specific companies, markets, or external data.

{ctx}"""
    return await call_ai(prompt, system=s, enable_search=True)


async def gen_suggestions(m: dict) -> list:
    r = _pj(await call_ai(f"""Generate 5 actionable scaling suggestions. Live metrics:
MRR: £{m.get('mrr',0):,.0f} | Clients: {m.get('clients',0)} | Talent: {m.get('talent',0)} | Tickets: {m.get('tickets',0)} | Margin: {m.get('margin',0):.0f}% | Leads: {m.get('leads',0)} | Tasks done: {m.get('tasks_done',0)} | Industries: {', '.join(m.get('industries',['General']))}
Return ONLY JSON array. Each: {{"title":"...","desc":"...","impact":"...","risk":"Low/Medium/High","cat":"growth/ops/finance/talent","pri":1-5}}""", temp=0.8))
    return r[:5] if isinstance(r, list) else [{"title": "AI Ready", "desc": "Connect DeepSeek API for intelligent suggestions", "impact": "Full AI", "risk": "Low", "cat": "ops", "pri": 1}]


async def score_lead(co, ind, web="", size="") -> dict:
    r = _pj(await call_ai(f"""Score lead for remote ops firm. Research the company first, then score. JSON only. Company: {co} | Industry: {ind} | Website: {web} | Size: {size}
Return: {{"score":0-100,"reasoning":"...","approach":"...","estimated_mrr":number,"services":["admin","marketing","sales","support","technical"],"outreach":"email template"}}""", temp=0.4, enable_search=True))
    return r or {"score": 50, "reasoning": "Review needed", "approach": "Direct outreach", "estimated_mrr": 3000, "services": [], "outreach": ""}


async def gen_sop(title, desc="") -> str:
    return await call_ai(f"Generate comprehensive SOP:\nTitle: {title}\nContext: {desc}\nFormat: ## Purpose, ## Scope, ## Prerequisites, ## Procedure (numbered), ## Quality Checks, ## Escalation, ## Metrics. Markdown. Detailed.")


async def analyze_health(name, mrr, tickets, days_silent, sla) -> dict:
    r = _pj(await call_ai(f"""Analyze churn risk. JSON only. Client: {name} | MRR: £{mrr:,.0f} | Open tickets: {tickets} | Days silent: {days_silent} | SLA: {sla}%
Return: {{"health":0-100,"risk":"low/medium/high/critical","factors":["..."],"actions":["..."],"retention":"...","upsell":"..."}}""", temp=0.3))
    return r or {"health": 70, "risk": "medium", "factors": ["Review needed"], "actions": ["Schedule call"]}


async def run_sim(cur: dict, months: int = 12, scenario: str = "moderate") -> dict:
    r = _pj(await call_ai(f"""Financial model. {months}-month projection for remote ops firm.
STATE: MRR: £{cur.get('mrr',0):,.0f} | Clients: {cur.get('clients',0)} | Talent: {cur.get('talent',0)} | Margin: {cur.get('margin',0):.0f}% | Avg MRR: £{cur.get('avg_mrr',0):,.0f}
SCENARIO: {scenario}
Return JSON: {{"months":[{{"m":1,"mrr":...,"clients":...,"talent":...,"expenses":...,"profit":...,"margin":...,"cumrev":...}}],"milestones":[{{"m":...,"event":"...","impact":"..."}}],"risks":["..."],"opps":["..."],"end":{{"mrr":...,"arr":...,"clients":...,"revenue":...,"profit":...}},"actions":[{{"m":...,"action":"...","result":"..."}}],"narrative":"2-3 paragraph executive summary"}}""", temp=0.6, max_tok=4000))
    return r or {"months": [], "narrative": "Configure AI for projections.", "end": {}, "milestones": [], "risks": [], "opps": [], "actions": []}


async def daily_briefing(m: dict) -> str:
    return await call_ai(f"""CEO daily briefing for Offshore Virtual (founded by Rashaad).
METRICS: MRR: £{m.get('mrr',0):,.0f} | Clients: {m.get('clients',0)} | Tickets: {m.get('tickets',0)} | SLA breaches: {m.get('sla',0)} | Tasks pending: {m.get('tasks',0)} | Leads: {m.get('leads',0)} | Utilization: {m.get('util',0):.0f}% | Margin: {m.get('margin',0):.0f}% | At-risk: {m.get('risk',0)} | Top talent: {m.get('top','')} | Low talent: {m.get('low','')}
Generate: 1. **Executive Summary** (3 sentences) 2. **Critical Actions** (top 3) 3. **Opportunities** (3 growth moves) 4. **Risks** 5. **Autopilot Recommendations**
Concise, decisive, actionable. Markdown.""", system=EXECUTIVES["ceo"]["system"])


async def gen_outreach(name, ind, pain="") -> dict:
    r = _pj(await call_ai(f"""Multi-channel outreach for remote ops firm targeting: {name} | Industry: {ind} | Pain: {pain or 'unknown'}
Return JSON: {{"subject":"...","email":"...","linkedin":"...","followup":"...","value_prop":"...","call_opener":"..."}}
Emails under 150 words. Consultative, not salesy. Sign from Rashaad, Founder, Offshore Virtual.""", temp=0.7))
    return r or {"subject": "Partnership opportunity", "email": "Draft needed", "linkedin": "", "followup": "", "value_prop": "", "call_opener": ""}


async def autopilot_execute(db, metrics: dict) -> list:
    actions = []
    from ..models import Ticket, Talent, Lead, Client, Task, AutopilotLog
    unassigned = db.query(Ticket).filter(Ticket.talent_id == None, Ticket.status == "new").all()
    available = db.query(Talent).filter(Talent.status == "active").order_by(Talent.current_utilization.asc()).all()
    if unassigned and available:
        for ticket in unassigned[:5]:
            best = available[0]
            ticket.talent_id = best.id
            ticket.status = "assigned"
            actions.append({"exec": "COO", "action": f"Auto-assigned {ticket.ref_code} to {best.full_name}", "type": "ticket_assign"})
            db.add(AutopilotLog(action_type="ticket_assign", description=f"Assigned {ticket.ref_code} to {best.full_name}", executive="coo"))
    clients = db.query(Client).filter(Client.status == "active", Client.health_score < 65, Client.at_risk == False).all()
    for c in clients:
        c.at_risk = True
        c.risk_factors = ["Health score below 65", "Autopilot flagged"]
        actions.append({"exec": "CRO", "action": f"Flagged {c.name} as at-risk (health: {c.health_score})", "type": "risk_flag"})
        db.add(AutopilotLog(action_type="risk_flag", description=f"Flagged {c.name} as at-risk", executive="cro"))
    unscored = db.query(Lead).filter(Lead.score == 0, Lead.status == "new").limit(3).all()
    for lead in unscored:
        try:
            result = await score_lead(lead.company_name or "", lead.industry or "", lead.website or "", lead.company_size or "")
            lead.score = result.get("score", 50)
            lead.estimated_mrr = result.get("estimated_mrr", 0)
            lead.ai_analysis = result.get("reasoning", "")
            actions.append({"exec": "CMO", "action": f"Scored lead {lead.company_name}: {lead.score}/100", "type": "lead_score"})
            db.add(AutopilotLog(action_type="lead_score", description=f"Scored {lead.company_name}: {lead.score}", executive="cmo"))
        except:
            pass
    low = db.query(Talent).filter(Talent.overall_score < 55, Talent.status == "active").all()
    for t in low:
        actions.append({"exec": "CHRO", "action": f"PIP recommended for {t.full_name} (score: {t.overall_score})", "type": "pip_flag"})
        db.add(AutopilotLog(action_type="pip_flag", description=f"PIP for {t.full_name}", executive="chro"))
    db.commit()
    return actions


async def global_intelligence(metrics: dict) -> dict:
    r = _pj(await call_ai(f"""As the AI operating system for Offshore Virtual, analyse these live metrics and return strategic intelligence.
MRR: £{metrics.get('mrr',0):,.0f} | Clients: {metrics.get('clients',0)} | Talent: {metrics.get('talent',0)} | Margin: {metrics.get('margin',0):.0f}% | Tickets: {metrics.get('tickets',0)}
Return JSON: {{"health":"green/yellow/red","summary":"...","actions":[{{"title":"...","desc":"...","priority":"critical/high/medium","owner":"ceo/coo/cfo"}}],"risks":[{{"title":"...","severity":"high/medium/low","mitigation":"..."}}],"opportunities":[{{"title":"...","potential":"...","effort":"low/medium/high"}}]}}""", temp=0.5))
    return r or {"health": "yellow", "summary": "Connect AI for intelligence.", "actions": [], "risks": [], "opportunities": []}


async def enhanced_simulation(cur: dict, months: int, scenario: str, custom: dict) -> dict:
    prompt = f"""Advanced financial model for Offshore Virtual. {months}-month {scenario} projection.
CURRENT STATE: MRR: £{cur.get('mrr',0):,.0f} | Clients: {cur.get('clients',0)} | Talent: {cur.get('talent',0)} | Margin: {cur.get('margin',0):.0f}% | Avg MRR/client: £{cur.get('avg_mrr',0):,.0f} | Talent cost: £{cur.get('tcost',0):,.0f} | Expenses: £{cur.get('expenses',0):,.0f} | Pipeline: £{cur.get('pipeline',0):,.0f} | Leads: {cur.get('leads',0)} | Industries: {', '.join(cur.get('industries',['General']))}
CUSTOM: {json.dumps(custom) if custom else 'None'}
Return JSON: {{
  "months": [{{"m":1,"mrr":...,"clients":...,"talent":...,"expenses":...,"profit":...,"margin":...,"cumrev":...}}],
  "milestones": [{{"m":...,"event":"...","impact":"..."}}],
  "risks": ["..."], "opportunities": ["..."],
  "hiring_plan": [{{"m":...,"role":"...","count":1,"cost":...}}],
  "end": {{"mrr":...,"arr":...,"clients":...,"talent":...,"revenue":...,"profit":...,"margin":...,"valuation_multiple":...,"estimated_valuation":...}},
  "actions": [{{"m":...,"action":"...","result":"...","owner":"ceo/coo/cfo/cmo/cro"}}],
  "narrative": "3-4 paragraph executive summary with specific numbers and milestones",
  "funding_scenario": {{"needed":true/false,"amount":...,"use_of_funds":"...","roi_timeline":"..."}}
}}"""
    r = _pj(await call_ai(prompt, system="You are a world-class financial modeller. Be specific with numbers. Every projection must be mathematically consistent. Return ONLY valid JSON.", temp=0.5, max_tok=5000))
    return r or {"months": [], "narrative": "Configure AI for projections.", "end": {}, "milestones": [], "risks": [], "opportunities": [], "hiring_plan": [], "actions": []}


CYCLE_SYSTEM = """You are the autonomous operating system for Offshore Virtual, a UK-based remote operations firm.
You have 7 executives: CEO (strategy), COO (operations), CFO (finance), CMO (growth), CRO (revenue), CTO (tech), CHRO (people).

YOUR JOB: Analyse the live business data below and return SPECIFIC, ACTIONABLE decisions.
Not suggestions. Decisions. Things that should be executed right now.

RULES:
- Every decision must reference specific clients, talent, tasks, or tickets by name/ID
- Include the executive who owns the decision
- Score confidence 0-1
- Flag anything that needs human approval
- Think about what scales this business from current state to £1M ARR in 12 months
- Be ruthless about efficiency, margins, and speed

Return ONLY valid JSON:
{
  "decisions": [{"executive": "coo", "action": "...", "entity_type": "ticket", "entity_id": 5, "confidence": 0.9, "auto_execute": true, "reasoning": "..."}],
  "alerts": [{"severity": "critical|warning|info", "title": "...", "detail": "...", "owner": "ceo"}],
  "metrics_review": {"health": "green|yellow|red", "biggest_risk": "...", "biggest_opportunity": "...", "recommended_focus": "..."},
  "scaling_ideas": [{"idea": "...", "potential_mrr_impact": 5000, "effort": "low|medium|high", "timeline": "this_week|this_month|this_quarter"}]
}"""


async def run_ai_cycle(db):
    from ..models import Client, Talent, Task, Ticket, Lead, AutopilotLog, AIActivity
    from sqlalchemy import func as sf
    clients = db.query(Client).filter(Client.status == "active").all()
    talent = db.query(Talent).filter(Talent.status == "active").all()
    tasks = db.query(Task).all()
    tickets = db.query(Ticket).all()
    leads = db.query(Lead).all()
    mrr = sum(c.mrr or 0 for c in clients)
    tcost = sum(t.hourly_rate * 160 for t in talent if t.hourly_rate)
    data_dump = f"""LIVE BUSINESS STATE:
MRR: £{mrr:,.0f} | ARR: £{mrr*12:,.0f} | Gross Margin: {((mrr-tcost)/mrr*100) if mrr else 0:.1f}%
Active Clients: {len(clients)} | Active Talent: {len(talent)}
Open Tickets: {len([t for t in tickets if t.status not in ('resolved','closed')])}
Pipeline: £{sum(l.estimated_mrr or 0 for l in leads if l.status in ('new','contacted','qualified','proposal')):,.0f}

CLIENTS:
{chr(10).join(f'  [{c.id}] {c.name} — £{c.mrr:,.0f}/mo, health={c.health_score}, CSAT={c.csat_score}' + (f' [AT RISK]' if c.at_risk else '') for c in clients)}

TALENT:
{chr(10).join(f'  [{t.id}] {t.full_name} — {t.role}, {t.location_country}, score={t.overall_score}, util={t.current_utilization:.0f}%, ${t.hourly_rate}/hr' for t in talent)}

OPEN TICKETS:
{chr(10).join(f'  [{t.id}] {t.ref_code} — {t.title}, priority={t.priority}, status={t.status}' for t in tickets if t.status not in ('resolved','closed'))}

PENDING TASKS:
{chr(10).join(f'  [{t.id}] {t.title} — priority={t.priority}, status={t.status}, talent={t.talent_id or "UNASSIGNED"}' for t in tasks if t.status not in ('completed',))}

LEADS:
{chr(10).join(f'  [{l.id}] {l.company_name} — {l.industry}, score={l.score or 0}, est_mrr=£{l.estimated_mrr or 0:,.0f}, status={l.status}' for l in leads if l.status not in ('won','lost'))}
"""
    result_str = await call_ai(data_dump, system=CYCLE_SYSTEM, temp=0.4, max_tok=4000)
    result = _pj(result_str)
    if not result:
        return {"decisions": [], "alerts": [], "metrics_review": {}, "scaling_ideas": [], "raw": result_str}
    for d in result.get("decisions", []):
        db.add(AIActivity(executive=d.get("executive", "system"), action_type="decision", summary=d.get("action", ""),
                          detail=d.get("reasoning", ""), entity_type=d.get("entity_type"), entity_id=d.get("entity_id"),
                          confidence=d.get("confidence", 0.5), executed=d.get("auto_execute", False)))
    for a in result.get("alerts", []):
        db.add(AIActivity(executive=a.get("owner", "system"), action_type="alert", summary=a.get("title", ""), detail=a.get("detail", ""), confidence=1.0))
    for s in result.get("scaling_ideas", []):
        db.add(AIActivity(executive="ceo", action_type="scaling_idea", summary=s.get("idea", ""),
                          detail=f"MRR impact: £{s.get('potential_mrr_impact', 0):,}, Effort: {s.get('effort', '?')}, Timeline: {s.get('timeline', '?')}", confidence=0.7))
    db.commit()
    return result
