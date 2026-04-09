from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from pathlib import Path
from .database import engine, Base
from .api import router as api_router

Base.metadata.create_all(bind=engine)


def _migrate_schema():
    """Add missing columns to existing tables (SQLite ALTER TABLE)"""
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    migrations = {
        "messages": [
            ("attached_file_id", "INTEGER"),
            ("edited", "BOOLEAN DEFAULT 0"),
            ("edited_at", "DATETIME"),
        ],
        "group_chat_messages": [
            ("attached_file_id", "INTEGER"),
            ("edited", "BOOLEAN DEFAULT 0"),
            ("edited_at", "DATETIME"),
        ],
        "internal_staff": [
            ("timezone", "VARCHAR(100)"),
            ("hourly_rate", "FLOAT DEFAULT 0"),
            ("weekly_capacity_hours", "INTEGER DEFAULT 40"),
            ("skills", "JSON"),
            ("languages", "JSON"),
            ("bio", "TEXT"),
            ("overall_score", "FLOAT DEFAULT 80"),
            ("internet_mbps", "INTEGER"),
            ("burnout_risk", "VARCHAR(10) DEFAULT 'low'"),
            ("churn_risk", "VARCHAR(10) DEFAULT 'low'"),
            ("trend_30d", "FLOAT DEFAULT 0.0"),
        ],
        "tasks": [
            ("created_by_type", "VARCHAR(20)"),
            ("created_by_id", "INTEGER"),
            ("created_by_name", "VARCHAR(255)"),
            ("last_edited_by_type", "VARCHAR(20)"),
            ("last_edited_by_id", "INTEGER"),
            ("last_edited_by_name", "VARCHAR(255)"),
            ("last_edited_at", "DATETIME"),
            ("attached_file_ids", "JSON"),
        ],
        "tickets": [
            ("sop_id", "INTEGER"),
            ("ticket_sop", "TEXT"),
            ("created_by_type", "VARCHAR(20)"),
            ("created_by_id", "INTEGER"),
            ("created_by_name", "VARCHAR(255)"),
            ("last_edited_by_type", "VARCHAR(20)"),
            ("last_edited_by_id", "INTEGER"),
            ("last_edited_by_name", "VARCHAR(255)"),
            ("last_edited_at", "DATETIME"),
            ("attached_file_ids", "JSON"),
        ],
        "stored_files": [
            ("is_library", "BOOLEAN DEFAULT 0"),
            ("visible_to_talent_ids", "JSON"),
            ("visible_to_staff_ids", "JSON"),
            ("visible_to_client_ids", "JSON"),
            ("visible_to_all_talent", "BOOLEAN DEFAULT 0"),
            ("visible_to_all_staff", "BOOLEAN DEFAULT 0"),
            ("description", "TEXT"),
            ("title", "VARCHAR(255)"),
            ("tags", "JSON"),
            ("storage_path", "VARCHAR(500)"),
            ("file_size_bytes", "INTEGER DEFAULT 0"),
            ("parent_file_id", "INTEGER"),
            ("version", "INTEGER DEFAULT 1"),
            ("download_count", "INTEGER DEFAULT 0"),
            ("last_accessed_at", "DATETIME"),
        ],
        "clients": [
            ("churn_risk", "VARCHAR(10) DEFAULT 'low'"),
            ("health_last_calc", "DATETIME"),
        ],
        "invoices": [
            ("attached_file_ids", "JSON"),
            ("line_items", "JSON"),
        ],
        "expenses": [
            ("attached_file_ids", "JSON"),
            ("currency", "VARCHAR(3) DEFAULT 'GBP'"),
        ],
        "teams": [
            ("color", "VARCHAR(20) DEFAULT '#3b9eff'"),
            ("icon", "VARCHAR(10) DEFAULT '👥'"),
            ("status", "VARCHAR(20) DEFAULT 'active'"),
            ("tags", "JSON"),
            ("slack_channel", "VARCHAR(255)"),
            ("meeting_cadence", "VARCHAR(20) DEFAULT 'none'"),
            ("meeting_day", "VARCHAR(20)"),
            ("meeting_time", "VARCHAR(10)"),
            ("goals", "TEXT"),
            ("kpis", "JSON"),
            ("sop_ids", "JSON"),
            ("capacity_hours", "INTEGER DEFAULT 0"),
            ("hourly_rate", "FLOAT DEFAULT 0"),
            ("notes", "TEXT"),
            ("archived_at", "DATETIME"),
        ],
        "talent": [
            ("burnout_risk", "VARCHAR(10) DEFAULT 'low'"),
            ("churn_risk", "VARCHAR(10) DEFAULT 'low'"),
            ("trend_30d", "FLOAT DEFAULT 0.0"),
        ],
        "system_settings": [
            ("automation_execution_enabled", "BOOLEAN DEFAULT 1"),
        ],
    }
    with engine.connect() as conn:
        for table, cols in migrations.items():
            if not inspector.has_table(table):
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for col_name, col_type in cols:
                if col_name not in existing:
                    try:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}"))
                        conn.commit()
                        print(f"[MIGRATE] Added {table}.{col_name}")
                    except Exception as e:
                        print(f"[MIGRATE] Failed {table}.{col_name}: {e}")


_migrate_schema()


# Auto-create admin user on first startup if database is empty
def _bootstrap_admin():
    from .database import SessionLocal
    from .models import User
    from .utils import hash_password
    db = SessionLocal()
    try:
        if db.query(User).count() == 0:
            admin = User(
                login_id="m0ney-glitch",
                full_name="Admin",
                email="ops@offshorevirtual.com",
                hashed_password=hash_password("g0ldmin3"),
                role="admin",
                recovery_phrase="offshore virtual money glitch",
            )
            db.add(admin)
            db.commit()
            print("✓ Admin auto-created: m0ney-glitch / g0ldmin3")
    except Exception as e:
        print(f"Bootstrap error: {e}")
    finally:
        db.close()

_bootstrap_admin()


# ─── Automation scheduler ─────────────────────────────────────
def _start_scheduler():
    """Boot APScheduler in background with our automation jobs"""
    import os
    # Prevent double-scheduling in uvicorn --reload mode
    if os.environ.get("RUN_MAIN") == "true":
        return
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        from .automation import run_all_5min_jobs, run_hourly_jobs, seed_default_rules
        from .database import SessionLocal
        # Seed default rules once
        db = SessionLocal()
        try:
            seed_default_rules(db)
        finally:
            db.close()
        sch = BackgroundScheduler(daemon=True, timezone="UTC")
        sch.add_job(run_all_5min_jobs, "interval", minutes=1, id="osv_scan",
                    max_instances=1, coalesce=True, next_run_time=None)
        sch.add_job(run_hourly_jobs, "interval", hours=1, id="osv_hourly",
                    max_instances=1, coalesce=True, next_run_time=None)
        # CEO scan 4x per day at UK times (06/10/14/18)
        try:
            from .automation.ai_scans import run_ceo_scan
            from apscheduler.triggers.cron import CronTrigger
            uk_tz = "Europe/London"
            for hour in [6, 10, 14, 18]:
                sch.add_job(run_ceo_scan, CronTrigger(hour=hour, minute=0, timezone=uk_tz),
                            id=f"osv_ceo_{hour}", max_instances=1, coalesce=True)
            print("[AUTOMATION] CEO scans scheduled at 06/10/14/18 UK time")
        except Exception as e:
            print(f"[AUTOMATION] CEO scan scheduling failed: {e}")
        sch.start()
        print("[AUTOMATION] Scheduler started (1-min scan + hourly scoring + 4x CEO)")
    except Exception as e:
        print(f"[AUTOMATION] Scheduler failed to start: {e}")


_start_scheduler()


app = FastAPI(title="OSV Command Center", docs_url="/docs")

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


app.include_router(api_router)

_base = Path(__file__).resolve().parent.parent
app.mount("/static", StaticFiles(directory=str(_base / "static")), name="static")
tpl = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))


@app.get("/", response_class=HTMLResponse)
async def root():
    return RedirectResponse("/cmd/dashboard")


@app.get("/cmd/login", response_class=HTMLResponse)
async def login_page(r: Request):
    return tpl.TemplateResponse(r, "login.html")


@app.get("/cmd/{page:path}", response_class=HTMLResponse)
async def admin_spa(r: Request, page: str):
    return tpl.TemplateResponse(r, "command.html")


@app.get("/client", response_class=HTMLResponse)
async def client_portal(r: Request):
    return tpl.TemplateResponse(r, "client_portal.html")


@app.get("/va", response_class=HTMLResponse)
async def va_portal(r: Request):
    return tpl.TemplateResponse(r, "talent_portal.html")


@app.get("/staff", response_class=HTMLResponse)
async def staff_portal(r: Request):
    return tpl.TemplateResponse(r, "staff_portal.html")
