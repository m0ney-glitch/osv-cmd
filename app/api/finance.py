from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy import func as sf
from typing import Optional
from pydantic import BaseModel
from ..database import get_db
from ..models import User, Client, Talent, Invoice, Expense
from .deps import _auth

router = APIRouter(prefix="/finance", tags=["finance"])


class InvoiceIn(BaseModel):
    client_id: Optional[int] = None
    amount: float
    currency: Optional[str] = "GBP"
    status: Optional[str] = "draft"
    description: Optional[str] = None
    due_date: Optional[str] = None

class ExpenseIn(BaseModel):
    category: str
    description: Optional[str] = None
    amount: float
    recurring: Optional[bool] = False
    currency: Optional[str] = "GBP"
    talent_id: Optional[int] = None
    date: Optional[str] = None


@router.get("/summary")
def fin_summary(db: Session = Depends(get_db), u: User = Depends(_auth)):
    mrr = float(db.query(sf.coalesce(sf.sum(Client.mrr), 0)).filter(Client.status == "active").scalar())
    invoiced = float(db.query(sf.coalesce(sf.sum(Invoice.amount), 0)).scalar())
    paid = float(db.query(sf.coalesce(sf.sum(Invoice.amount), 0)).filter(Invoice.status == "paid").scalar())
    expenses = float(db.query(sf.coalesce(sf.sum(Expense.amount), 0)).scalar())
    tcost = sum(t.hourly_rate * 160 for t in db.query(Talent).filter(Talent.status == "active") if t.hourly_rate)
    gp = mrr - tcost; gm = (gp / mrr * 100) if mrr else 0
    np = gp - expenses; nm = (np / mrr * 100) if mrr else 0
    return {"mrr": mrr, "arr": mrr * 12, "invoiced": invoiced, "paid": paid, "outstanding": invoiced - paid,
            "expenses": expenses, "talent_cost": tcost, "gross_profit": gp, "gross_margin": round(gm, 1),
            "net_profit": np, "net_margin": round(nm, 1)}


@router.get("/invoices")
def list_inv(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": i.id, "ref_code": i.ref_code, "client_id": i.client_id, "amount": i.amount,
             "currency": i.currency, "status": i.status, "description": i.description,
             "attached_file_ids": i.attached_file_ids or [],
             "due_date": i.due_date.isoformat() if i.due_date else None,
             "paid_at": i.paid_at.isoformat() if i.paid_at else None,
             "created_at": i.created_at.isoformat() if i.created_at else None}
            for i in db.query(Invoice).order_by(Invoice.created_at.desc())]


@router.post("/invoices", status_code=201)
def create_inv(d: InvoiceIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from datetime import datetime
    data = d.model_dump()
    dd = data.pop("due_date", None)
    if dd:
        try:
            data["due_date"] = datetime.fromisoformat(dd.replace("Z", "+00:00"))
        except Exception:
            data["due_date"] = None
    cnt = db.query(Invoice).count() + 1
    inv = Invoice(**data, ref_code=f"INV-{cnt:04d}"); db.add(inv); db.commit()
    return {"id": inv.id, "ref_code": inv.ref_code}


@router.put("/invoices/{i}")
async def update_inv(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from datetime import datetime
    inv = db.query(Invoice).filter(Invoice.id == i).first()
    if not inv: raise HTTPException(404)
    body = await req.json()
    for k, v in body.items():
        if not hasattr(inv, k): continue
        if k in ("due_date", "paid_at") and isinstance(v, str) and v:
            try:
                v = datetime.fromisoformat(v.replace("Z", "+00:00"))
            except Exception:
                continue
        setattr(inv, k, v)
    db.commit()
    return {"ok": True}


@router.delete("/invoices/{i}", status_code=204)
def del_inv(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    inv = db.query(Invoice).filter(Invoice.id == i).first()
    if not inv: raise HTTPException(404)
    db.delete(inv); db.commit()


@router.get("/expenses")
def list_exp(db: Session = Depends(get_db), u: User = Depends(_auth)):
    return [{"id": e.id, "category": e.category, "description": e.description, "amount": e.amount,
             "currency": e.currency or "GBP", "recurring": e.recurring, "talent_id": e.talent_id,
             "attached_file_ids": e.attached_file_ids or [],
             "date": e.date.isoformat() if e.date else None,
             "created_at": e.created_at.isoformat() if e.created_at else None}
            for e in db.query(Expense).order_by(Expense.created_at.desc())]


@router.post("/expenses", status_code=201)
def create_exp(d: ExpenseIn, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from datetime import datetime
    data = d.model_dump()
    dt = data.pop("date", None)
    if dt:
        try:
            data["date"] = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except Exception:
            data["date"] = None
    e = Expense(**data); db.add(e); db.commit()
    return {"id": e.id}


@router.put("/expenses/{i}")
async def update_exp(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from datetime import datetime
    e = db.query(Expense).filter(Expense.id == i).first()
    if not e: raise HTTPException(404)
    body = await req.json()
    for k, v in body.items():
        if not hasattr(e, k): continue
        if k == "date" and isinstance(v, str) and v:
            try:
                v = datetime.fromisoformat(v.replace("Z", "+00:00"))
            except Exception:
                continue
        setattr(e, k, v)
    db.commit()
    return {"ok": True}


@router.delete("/expenses/{i}", status_code=204)
def del_exp(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    e = db.query(Expense).filter(Expense.id == i).first()
    if not e: raise HTTPException(404)
    db.delete(e); db.commit()


# ─── Invoice attachments ───
@router.post("/invoices/{i}/attach-file")
async def attach_file_to_invoice(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    inv = db.query(Invoice).filter(Invoice.id == i).first()
    if not inv: raise HTTPException(404)
    body = await req.json()
    file_id = body.get("file_id")
    if not file_id: raise HTTPException(400, "file_id required")
    current = list(inv.attached_file_ids or [])
    if file_id not in current:
        current.append(file_id)
    inv.attached_file_ids = current
    db.commit()
    return {"ok": True, "attached_file_ids": current}


@router.delete("/invoices/{i}/attach-file/{file_id}")
def detach_file_from_invoice(i: int, file_id: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    inv = db.query(Invoice).filter(Invoice.id == i).first()
    if not inv: raise HTTPException(404)
    inv.attached_file_ids = [fid for fid in (inv.attached_file_ids or []) if fid != file_id]
    db.commit()
    return {"ok": True}


@router.get("/invoices/{i}/files")
def get_invoice_files(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import StoredFile
    inv = db.query(Invoice).filter(Invoice.id == i).first()
    if not inv: raise HTTPException(404)
    file_ids = inv.attached_file_ids or []
    files = db.query(StoredFile).filter(StoredFile.id.in_(file_ids)).all() if file_ids else []
    return [{"id": f.id, "filename": f.filename, "file_type": f.file_type,
             "title": getattr(f, 'title', None),
             "file_size_bytes": getattr(f, 'file_size_bytes', 0)} for f in files]


# ─── Expense attachments ───
@router.post("/expenses/{i}/attach-file")
async def attach_file_to_expense(i: int, req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    e = db.query(Expense).filter(Expense.id == i).first()
    if not e: raise HTTPException(404)
    body = await req.json()
    file_id = body.get("file_id")
    if not file_id: raise HTTPException(400, "file_id required")
    current = list(e.attached_file_ids or [])
    if file_id not in current:
        current.append(file_id)
    e.attached_file_ids = current
    db.commit()
    return {"ok": True, "attached_file_ids": current}


@router.delete("/expenses/{i}/attach-file/{file_id}")
def detach_file_from_expense(i: int, file_id: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    e = db.query(Expense).filter(Expense.id == i).first()
    if not e: raise HTTPException(404)
    e.attached_file_ids = [fid for fid in (e.attached_file_ids or []) if fid != file_id]
    db.commit()
    return {"ok": True}


@router.get("/expenses/{i}/files")
def get_expense_files(i: int, db: Session = Depends(get_db), u: User = Depends(_auth)):
    from ..models import StoredFile
    e = db.query(Expense).filter(Expense.id == i).first()
    if not e: raise HTTPException(404)
    file_ids = e.attached_file_ids or []
    files = db.query(StoredFile).filter(StoredFile.id.in_(file_ids)).all() if file_ids else []
    return [{"id": f.id, "filename": f.filename, "file_type": f.file_type,
             "title": getattr(f, 'title', None),
             "file_size_bytes": getattr(f, 'file_size_bytes', 0)} for f in files]
