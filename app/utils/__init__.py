import bcrypt as _bcrypt
from jose import JWTError, jwt
from datetime import datetime, timedelta
import pyotp, qrcode, io, base64, hashlib, secrets
from ..config import settings

ALGORITHM = "HS256"
TOKEN_EXPIRE = 480
_login_attempts = {}


def verify_password(plain: str, hashed: str) -> bool:
    return _bcrypt.checkpw(plain.encode(), hashed.encode())


def hash_password(pw: str) -> str:
    return _bcrypt.hashpw(pw.encode(), _bcrypt.gensalt(rounds=12)).decode()


def create_token(data: dict, minutes: int = TOKEN_EXPIRE) -> str:
    d = data.copy()
    d["exp"] = datetime.utcnow() + timedelta(minutes=minutes)
    d["jti"] = secrets.token_hex(8)
    return jwt.encode(d, settings.JWT_SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        return None


def make_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.totp.TOTP(secret).provisioning_uri(name=email, issuer_name="OSV Command Center")


def verify_totp(secret: str, code: str) -> bool:
    return pyotp.TOTP(secret).verify(code, valid_window=1)


def qr_base64(uri: str) -> str:
    qr = qrcode.make(uri)
    buf = io.BytesIO()
    qr.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def check_rate_limit(key: str, max_attempts: int = 5, window: int = 900) -> bool:
    now = datetime.utcnow().timestamp()
    if key not in _login_attempts:
        _login_attempts[key] = []
    _login_attempts[key] = [t for t in _login_attempts[key] if now - t < window]
    if len(_login_attempts[key]) >= max_attempts:
        return False
    _login_attempts[key].append(now)
    return True


def fingerprint(data: str) -> str:
    return hashlib.sha256(f"{settings.SECRET_KEY}:{data}".encode()).hexdigest()[:16]


def log_activity(db, actor_type: str, actor_name: str, action: str,
                 entity_type: str = "", entity_id = None, detail: str = ""):
    """Append an entry to the activity log. Call from any route to track what happened."""
    from ..models import ActivityLog
    try:
        db.add(ActivityLog(actor_type=actor_type, actor_name=actor_name,
                           action=action, entity_type=entity_type,
                           entity_id=entity_id, detail=detail[:1000] if detail else None))
        db.commit()
    except Exception:
        try: db.rollback()
        except Exception: pass
