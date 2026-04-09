from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from ..database import get_db
from ..models import User
from ..config import settings
from ..services.telegram import tg_send, tg_get_chat_id, notify_custom
from .deps import _auth

router = APIRouter(prefix="/telegram", tags=["telegram"])


@router.get("/status")
async def tg_status(u: User = Depends(_auth)):
    """Check if Telegram is configured."""
    return {
        "bot_configured": bool(settings.TELEGRAM_BOT_TOKEN),
        "chat_configured": bool(settings.TELEGRAM_CHAT_ID),
        "ready": bool(settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID),
    }


@router.get("/setup")
async def tg_setup(u: User = Depends(_auth)):
    """Auto-detect chat ID from most recent message to the bot."""
    if not settings.TELEGRAM_BOT_TOKEN:
        raise HTTPException(400, "Add TELEGRAM_BOT_TOKEN to your .env first")
    result = await tg_get_chat_id()
    if not result["ok"]:
        raise HTTPException(400, result["error"])
    # Store it in settings (runtime only — user should also add to .env)
    settings.TELEGRAM_CHAT_ID = result["chat_id"]
    # Send confirmation
    await tg_send("✅ <b>OSV Command Centre connected!</b>\nYou'll receive notifications here.")
    return {
        "ok": True,
        "chat_id": result["chat_id"],
        "name": result["name"],
        "message": f"Connected! Chat ID: {result['chat_id']}. Add TELEGRAM_CHAT_ID={result['chat_id']} to your .env to persist."
    }


@router.post("/test")
async def tg_test(u: User = Depends(_auth)):
    """Send a test notification."""
    ok = await tg_send("🧪 <b>Test from OSV Command Centre</b>\nNotifications are working!")
    if not ok:
        raise HTTPException(500, "Failed to send. Check bot token and chat ID.")
    return {"ok": True}


@router.post("/send")
async def tg_custom(req: Request, u: User = Depends(_auth)):
    """Send a custom notification."""
    body = await req.json()
    title = body.get("title", "Notification")
    message = body.get("message", "")
    emoji = body.get("emoji", "📢")
    ok = await notify_custom(title, message, emoji)
    if not ok:
        raise HTTPException(500, "Send failed")
    return {"ok": True}


@router.post("/set-chat-id")
async def tg_set_chat(req: Request, u: User = Depends(_auth)):
    """Manually set chat ID at runtime."""
    body = await req.json()
    cid = body.get("chat_id", "").strip()
    if not cid:
        raise HTTPException(400, "chat_id required")
    settings.TELEGRAM_CHAT_ID = cid
    await tg_send("✅ <b>Chat ID updated!</b>\nOSV notifications active.")
    return {"ok": True, "chat_id": cid}


@router.get("/settings")
def tg_get_settings(db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Get Telegram category preferences and bot status"""
    from ..models import SystemSettings
    row = db.query(SystemSettings).filter(SystemSettings.id == 1).first()
    if not row:
        row = SystemSettings(id=1)
        db.add(row); db.commit(); db.refresh(row)
    token = settings.TELEGRAM_BOT_TOKEN or ""
    masked = (f"••••••••{token[-4:]}" if len(token) >= 4 else "")
    return {
        "enabled": bool(row.telegram_enabled),
        "categories": row.telegram_categories or {},
        "bot_token_masked": masked,
        "bot_configured": bool(token),
        "chat_id": settings.TELEGRAM_CHAT_ID or "",
        "chat_configured": bool(settings.TELEGRAM_CHAT_ID),
    }


@router.put("/settings")
async def tg_update_settings(req: Request, db: Session = Depends(get_db), u: User = Depends(_auth)):
    """Update Telegram category preferences"""
    from ..models import SystemSettings
    from datetime import datetime
    body = await req.json()
    row = db.query(SystemSettings).filter(SystemSettings.id == 1).first()
    if not row:
        row = SystemSettings(id=1)
        db.add(row)
    if "enabled" in body:
        row.telegram_enabled = bool(body["enabled"])
    if "categories" in body and isinstance(body["categories"], dict):
        row.telegram_categories = body["categories"]
    row.updated_at = datetime.utcnow()
    db.commit()
    return {"ok": True}
