"""
Telegram push notification service for OSV Command Centre.

Setup:
1. Message @BotFather on Telegram, send /newbot, follow prompts
2. Copy the bot token into .env as TELEGRAM_BOT_TOKEN
3. Message your new bot (say anything)
4. Hit GET /api/telegram/setup in the app — it finds your chat ID automatically
   OR manually set TELEGRAM_CHAT_ID in .env
"""
import httpx
from ..config import settings

TG_API = "https://api.telegram.org/bot{token}"


async def tg_send(message: str, parse_mode: str = "HTML") -> bool:
    """Send a Telegram message. Returns True on success."""
    if not settings.TELEGRAM_BOT_TOKEN or not settings.TELEGRAM_CHAT_ID:
        return False
    try:
        url = f"{TG_API.format(token=settings.TELEGRAM_BOT_TOKEN)}/sendMessage"
        async with httpx.AsyncClient(timeout=10.0) as c:
            r = await c.post(url, json={
                "chat_id": settings.TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": parse_mode,
                "disable_web_page_preview": True,
            })
            return r.status_code == 200
    except Exception:
        return False


async def tg_get_chat_id() -> dict:
    """Get the most recent chat ID from bot updates."""
    if not settings.TELEGRAM_BOT_TOKEN:
        return {"ok": False, "error": "No TELEGRAM_BOT_TOKEN set"}
    try:
        url = f"{TG_API.format(token=settings.TELEGRAM_BOT_TOKEN)}/getUpdates"
        async with httpx.AsyncClient(timeout=10.0) as c:
            r = await c.get(url)
            data = r.json()
            if not data.get("ok") or not data.get("result"):
                return {"ok": False, "error": "No messages found. Send any message to your bot first."}
            # Get the most recent message's chat ID
            last = data["result"][-1]
            chat = last.get("message", {}).get("chat", {})
            chat_id = str(chat.get("id", ""))
            name = chat.get("first_name", "") + " " + chat.get("last_name", "")
            return {"ok": True, "chat_id": chat_id, "name": name.strip()}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── Notification templates ──

async def notify_ticket(title: str, client: str, priority: str):
    emoji = {"critical": "🔴", "high": "🟠", "medium": "🟡"}.get(priority, "⚪")
    await tg_send(f"{emoji} <b>New Ticket</b>\n{title}\nClient: {client}\nPriority: {priority}")


async def notify_sla_breach(ticket_title: str, client: str):
    await tg_send(f"🚨 <b>SLA Breach</b>\n{ticket_title}\nClient: {client}")


async def notify_lead(company: str, source: str = "", est_mrr: float = 0):
    await tg_send(f"💰 <b>New Lead</b>\n{company}\nSource: {source or '—'}\nEst MRR: £{est_mrr:,.0f}")


async def notify_client_risk(client: str, reason: str = ""):
    await tg_send(f"⚠️ <b>Client At Risk</b>\n{client}\n{reason}")


async def notify_talent_clock(name: str, action: str):
    emoji = "🟢" if action == "in" else "🔴"
    await tg_send(f"{emoji} <b>{name}</b> clocked {action}")


async def notify_ai_alert(exec_name: str, title: str, body: str):
    await tg_send(f"🤖 <b>AI {exec_name}</b>\n{title}\n\n{body}")


async def notify_message(sender: str, preview: str):
    await tg_send(f"💬 <b>{sender}</b>\n{preview[:200]}")


async def notify_invoice(client: str, amount: float, status: str):
    await tg_send(f"📄 <b>Invoice {status}</b>\n{client} — £{amount:,.0f}")


async def notify_custom(title: str, body: str, emoji: str = "📢"):
    await tg_send(f"{emoji} <b>{title}</b>\n{body}")
