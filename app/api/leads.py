from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Optional
from pydantic import BaseModel
from ..database import get_db
from ..models import User, Lead
from ..services import score_lead, gen_outreach
from .deps import _auth, _ld

router = APIRouter(prefix="/leads", tags=["leads"])


class LeadIn(BaseModel):
    company_name: Optional[str] = None; website: Optional[str] = None; industry: Optional[str] = None
    company_size: Optional[str] = None; contact_name: Optional[str] = None; contact_email: Optional[str] = None
    contact_phone: Optional[str] = None; contact_title: Optional[str] = None
    source: Optional[str] = "manual"; status: Optional[str] = "new"; notes: Optional[str] = None
    location_region: Optional[str] = None; location_country: Optional[str] = None


@router.get("")
def list_leads(status: Optional[str] = None, db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(Lead)
    if status: q = q.filter(Lead.status == status)
    return [_ld(l) for l in q.order_by(Lead.score.desc())]


@router.post("", status_code=201)
def create_lead(d: LeadIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    l = Lead(**d.model_dump()); db.add(l); db.commit(); db.refresh(l)
    import asyncio
    from ..services.telegram import notify_lead
    asyncio.create_task(notify_lead(l.company_name or "", l.source or "", l.estimated_mrr or 0))
    return _ld(l)


@router.put("/{i}")
def update_lead(i: int, d: LeadIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    l = db.query(Lead).filter(Lead.id == i).first()
    if not l: raise HTTPException(404)
    for k, v in d.model_dump(exclude_unset=True).items(): setattr(l, k, v)
    db.commit(); db.refresh(l)
    return _ld(l)


@router.delete("/{i}", status_code=204)
def del_lead(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    l = db.query(Lead).filter(Lead.id == i).first()
    if not l: raise HTTPException(404)
    db.delete(l); db.commit()


@router.post("/{i}/ai-score")
async def ai_score(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    l = db.query(Lead).filter(Lead.id == i).first()
    if not l: raise HTTPException(404)
    r = await score_lead(l.company_name or "", l.industry or "", l.website or "", l.company_size or "")
    l.score = r.get("score", 0); l.estimated_mrr = r.get("estimated_mrr", 0); l.ai_analysis = r.get("reasoning", "")
    db.commit()
    return r


@router.post("/{i}/outreach")
async def ai_outreach(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    l = db.query(Lead).filter(Lead.id == i).first()
    if not l: raise HTTPException(404)
    return await gen_outreach(l.company_name or "", l.industry or "", l.notes or "")
