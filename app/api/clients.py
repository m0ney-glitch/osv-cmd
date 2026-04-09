from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import Optional
from pydantic import BaseModel
from ..database import get_db
from ..models import User, Client, Ticket, TalentAssignment
from ..utils import hash_password
from ..services import analyze_health
from .deps import _auth, _cd

router = APIRouter(prefix="/clients", tags=["clients"])


class ClientIn(BaseModel):
    name: str; industry: Optional[str] = None; website: Optional[str] = None
    billing_address: Optional[str] = None; status: Optional[str] = "active"; tier: Optional[str] = None
    mrr: Optional[float] = 0; notes: Optional[str] = None
    login_id: Optional[str] = None; portal_enabled: Optional[bool] = False; portal_password: Optional[str] = None
    primary_contact_email: Optional[str] = None; primary_contact_name: Optional[str] = None
    location_region: Optional[str] = None; location_country: Optional[str] = None; location_city: Optional[str] = None
    languages: Optional[list] = []


@router.get("")
def list_clients(status: Optional[str] = None, db: Session = Depends(get_db), u: User = Depends(_auth)):
    q = db.query(Client)
    if status:
        q = q.filter(Client.status == status)
    return [_cd(c) for c in q.order_by(Client.mrr.desc())]


@router.post("", status_code=201)
def create_client(d: ClientIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = Client(**d.model_dump(exclude={"portal_enabled", "login_id", "portal_password"}))
    if d.login_id:
        c.login_id = d.login_id.strip().lower()
        c.portal_password_hash = hash_password(d.portal_password or "Client2026!")
        c.portal_enabled = d.portal_enabled or True
    db.add(c); db.commit(); db.refresh(c)
    return _cd(c)


@router.get("/{i}")
def get_client(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(Client).filter(Client.id == i).first()
    if not c: raise HTTPException(404)
    d = _cd(c)
    d["contacts"] = [{"id": co.id, "name": co.name, "email": co.email, "phone": co.phone, "role": co.role} for co in c.contacts]
    d["team"] = [{"talent_id": a.talent_id, "role": a.role_on_account, "hours": a.hours_per_week}
                 for a in db.query(TalentAssignment).filter(TalentAssignment.client_id == i, TalentAssignment.is_active == True)]
    return d


@router.put("/{i}")
def update_client(i: int, d: ClientIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(Client).filter(Client.id == i).first()
    if not c: raise HTTPException(404)
    for k, v in d.model_dump(exclude_unset=True).items():
        if k == "portal_password" and v:
            c.portal_password_hash = hash_password(v)
        elif k != "portal_password":
            setattr(c, k, v)
    db.commit(); db.refresh(c)
    return _cd(c)


@router.delete("/{i}", status_code=204)
def del_client(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(Client).filter(Client.id == i).first()
    if not c: raise HTTPException(404)
    db.delete(c); db.commit()


@router.post("/{i}/analyze")
async def analyze_c(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    c = db.query(Client).filter(Client.id == i).first()
    if not c: raise HTTPException(404)
    ot = db.query(Ticket).filter(Ticket.client_id == i, Ticket.status.notin_(["resolved", "closed"])).count()
    return await analyze_health(c.name, c.mrr or 0, ot, 7, c.sla_compliance or 100)


@router.post("/{i}/reset-password")
async def reset_client_password(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Reset a client's portal password. Returns the new plain-text password ONCE."""
    from ..utils import log_activity
    import secrets, string
    c = db.query(Client).filter(Client.id == i).first()
    if not c: raise HTTPException(404)
    body = {}
    try: body = await req.json()
    except: pass
    new_pw = body.get("password", "").strip()
    if not new_pw:
        alphabet = string.ascii_letters + string.digits
        new_pw = ''.join(secrets.choice(alphabet) for _ in range(12))
    c.portal_password_hash = hash_password(new_pw)
    db.commit()
    log_activity(db, "admin", u.full_name, "reset_password", "client", c.id,
                 f"Password reset for {c.name}")
    return {"ok": True, "login_id": c.login_id, "password": new_pw,
            "message": "Save this password now — it will not be shown again."}
