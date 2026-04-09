from fastapi import APIRouter, Depends, HTTPException, Response, Request
from sqlalchemy.orm import Session
from pydantic import BaseModel
from ..database import get_db
from ..models import User
from ..utils import verify_password, hash_password, create_token, decode_token, make_totp_secret, totp_uri, verify_totp, qr_base64, check_rate_limit
from .deps import _auth

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    login_id: str
    password: str

class TFAIn(BaseModel):
    code: str


@router.post("/login")
def login(d: LoginIn, resp: Response, req: Request, db: Session = Depends(get_db)):
    ip = req.client.host if req.client else "0"
    if not check_rate_limit(ip):
        raise HTTPException(429, "Too many attempts. Wait 15 minutes.")
    u = db.query(User).filter(User.login_id == d.login_id).first()
    if not u or not verify_password(d.password, u.hashed_password):
        raise HTTPException(401, "Invalid credentials")
    temp = create_token({"sub": str(u.id), "pending_2fa": True}, minutes=10)
    if not u.totp_secret:
        u.totp_secret = make_totp_secret()
        u.is_2fa_enabled = False
        db.commit()
    if not u.is_2fa_enabled:
        uri = totp_uri(u.totp_secret, u.email)
        return {"requires_2fa_setup": True, "temp_token": temp,
                "qr_code": qr_base64(uri), "secret": u.totp_secret,
                "user": {"id": u.id, "full_name": u.full_name, "login_id": u.login_id}}
    return {"requires_2fa": True, "temp_token": temp,
            "user": {"id": u.id, "full_name": u.full_name, "login_id": u.login_id}}


@router.post("/verify-2fa")
def verify_2fa(d: TFAIn, temp_token: str, resp: Response, db: Session = Depends(get_db)):
    p = decode_token(temp_token)
    if not p or not p.get("pending_2fa"): raise HTTPException(400, "Invalid or expired session")
    u = db.query(User).filter(User.id == int(p["sub"])).first()
    if not u or not u.totp_secret: raise HTTPException(400, "2FA not configured")
    if not verify_totp(u.totp_secret, d.code): raise HTTPException(400, "Invalid 2FA code")
    if not u.is_2fa_enabled: u.is_2fa_enabled = True; db.commit()
    token = create_token({"sub": str(u.id)})
    resp.set_cookie("access_token", token, httponly=True, samesite="lax", max_age=28800)
    return {"access_token": token, "user": {"id": u.id, "full_name": u.full_name, "login_id": u.login_id, "is_2fa_enabled": True, "autopilot": u.autopilot_enabled}}


@router.post("/2fa/reset")
def reset_2fa(u: User = Depends(_auth), db: Session = Depends(get_db)):
    s = make_totp_secret(); uri = totp_uri(s, u.email)
    u.totp_secret = s; u.is_2fa_enabled = False; db.commit()
    return {"qr_code": qr_base64(uri), "secret": s}


@router.post("/2fa/reset-via-password")
def reset_2fa_pw(d: LoginIn, db: Session = Depends(get_db)):
    u = db.query(User).filter(User.login_id == d.login_id).first()
    if not u or not verify_password(d.password, u.hashed_password):
        raise HTTPException(401, "Invalid credentials")
    s = make_totp_secret(); uri = totp_uri(s, u.email)
    u.totp_secret = s; u.is_2fa_enabled = False; db.commit()
    temp = create_token({"sub": str(u.id), "pending_2fa": True}, minutes=10)
    return {"requires_2fa_setup": True, "temp_token": temp, "qr_code": qr_base64(uri), "secret": s,
            "user": {"id": u.id, "full_name": u.full_name, "login_id": u.login_id}}


@router.post("/2fa/confirm-reset")
def confirm_2fa_reset(d: TFAIn, u: User = Depends(_auth), db: Session = Depends(get_db)):
    if not u.totp_secret: raise HTTPException(400, "Run reset first")
    if not verify_totp(u.totp_secret, d.code): raise HTTPException(400, "Invalid code")
    u.is_2fa_enabled = True; db.commit()
    return {"ok": True}


@router.post("/2fa/reset-from-login")
def reset_2fa_from_login(d: LoginIn, db: Session = Depends(get_db)):
    u = db.query(User).filter(User.login_id == d.login_id).first()
    if not u or not verify_password(d.password, u.hashed_password):
        raise HTTPException(401, "Invalid credentials")
    s = make_totp_secret(); u.totp_secret = s; u.is_2fa_enabled = False; db.commit()
    return {"ok": True, "message": "2FA reset. Log in again to scan new QR code."}


@router.post("/logout")
def logout(resp: Response):
    resp.delete_cookie("access_token")
    return {"ok": True}


class RecoveryIn(BaseModel):
    phrase: str

@router.post("/verify-recovery")
def verify_recovery(d: RecoveryIn, temp_token: str, resp: Response, db: Session = Depends(get_db)):
    """Bypass 2FA using recovery phrase"""
    p = decode_token(temp_token)
    if not p or not p.get("pending_2fa"): raise HTTPException(400, "Invalid or expired session")
    u = db.query(User).filter(User.id == int(p["sub"])).first()
    if not u: raise HTTPException(400, "User not found")
    if not u.recovery_phrase: raise HTTPException(400, "No recovery phrase set. Contact admin.")
    if d.phrase.strip().lower() != u.recovery_phrase.strip().lower():
        raise HTTPException(401, "Invalid recovery phrase")
    # Reset 2FA so they set up fresh on next login
    u.totp_secret = make_totp_secret()
    u.is_2fa_enabled = False
    db.commit()
    token = create_token({"sub": str(u.id)})
    resp.set_cookie("access_token", token, httponly=True, samesite="lax", max_age=28800)
    return {"access_token": token, "user": {"id": u.id, "full_name": u.full_name, "login_id": u.login_id, "is_2fa_enabled": False, "autopilot": u.autopilot_enabled}}


class RecoveryLoginIn(BaseModel):
    login_id: str
    phrase: str

@router.post("/recover")
def recover_login(d: RecoveryLoginIn, resp: Response, db: Session = Depends(get_db)):
    """Full recovery login — use when you've lost both your password AND 2FA device.
    Logs in using only login_id + recovery phrase, then requires password + 2FA reset."""
    u = db.query(User).filter(User.login_id == d.login_id).first()
    if not u: raise HTTPException(401, "Invalid credentials")
    if not u.recovery_phrase: raise HTTPException(400, "No recovery phrase set")
    if d.phrase.strip().lower() != u.recovery_phrase.strip().lower():
        raise HTTPException(401, "Invalid recovery phrase")
    # Reset 2FA, grant full session
    u.totp_secret = make_totp_secret()
    u.is_2fa_enabled = False
    db.commit()
    token = create_token({"sub": str(u.id)})
    resp.set_cookie("access_token", token, httponly=True, samesite="lax", max_age=28800)
    return {"access_token": token, "user": {"id": u.id, "full_name": u.full_name, "login_id": u.login_id, "is_2fa_enabled": False},
            "message": "Recovered. Please change your password and re-enable 2FA from Settings."}


@router.get("/me")
def me(u: User = Depends(_auth)):
    return {"id": u.id, "login_id": u.login_id, "email": u.email, "full_name": u.full_name,
            "is_2fa_enabled": u.is_2fa_enabled, "autopilot": u.autopilot_enabled}


@router.get("/recovery-phrase")
def get_recovery_phrase(u: User = Depends(_auth)):
    """Reveal the authenticated admin's recovery phrase (for safekeeping)"""
    if not u.recovery_phrase:
        raise HTTPException(404, "No recovery phrase set")
    return {"recovery_phrase": u.recovery_phrase}


@router.post("/recovery-phrase/rotate")
def rotate_recovery_phrase(u: User = Depends(_auth), db: Session = Depends(get_db)):
    """Generate a fresh recovery phrase for the admin"""
    import secrets
    words = ["offshore","virtual","money","glitch","command","center","beacon","storm","phoenix",
             "atlas","ember","summit","vault","orbit","nexus","forge","cobalt","zenith","harbor","aurora"]
    phrase = " ".join(secrets.choice(words) for _ in range(4))
    u.recovery_phrase = phrase
    db.commit()
    return {"recovery_phrase": phrase}


@router.post("/2fa/setup")
def setup_2fa(u: User = Depends(_auth), db: Session = Depends(get_db)):
    s = make_totp_secret(); uri = totp_uri(s, u.email); u.totp_secret = s; db.commit()
    return {"qr_code": qr_base64(uri), "secret": s}


@router.post("/2fa/enable")
def enable_2fa(d: TFAIn, u: User = Depends(_auth), db: Session = Depends(get_db)):
    if not u.totp_secret: raise HTTPException(400, "Run setup first")
    if not verify_totp(u.totp_secret, d.code): raise HTTPException(400, "Invalid code")
    u.is_2fa_enabled = True; db.commit()
    return {"ok": True}


@router.post("/autopilot/toggle")
def toggle_ap(u: User = Depends(_auth), db: Session = Depends(get_db)):
    u.autopilot_enabled = not u.autopilot_enabled; db.commit()
    return {"autopilot": u.autopilot_enabled}
