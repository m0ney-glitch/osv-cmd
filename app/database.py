import os
import sys
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from .config import settings

# Auto-detect Railway volume mount and use it for persistence
db_url = settings.DATABASE_URL

# Try the volume first - if /app/data exists or can be created, use it
volume_dir = "/app/data"
try:
    os.makedirs(volume_dir, exist_ok=True)
    # Test we can actually write to it
    test_file = os.path.join(volume_dir, ".write_test")
    with open(test_file, "w") as f:
        f.write("test")
    os.remove(test_file)
    db_url = f"sqlite:///{volume_dir}/osv.db"
    print(f"[DB] Using persistent volume: {db_url}", file=sys.stderr)
except (OSError, PermissionError) as e:
    print(f"[DB] Volume not available ({e}), using ephemeral DB: {db_url}", file=sys.stderr)
    print(f"[DB] WARNING: Data will be lost on every redeploy!", file=sys.stderr)

ca = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
engine = create_engine(db_url, pool_pre_ping=True, connect_args=ca)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
