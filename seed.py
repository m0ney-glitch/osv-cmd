"""Run this once to set up the database and create the admin user.
Usage: python seed.py
"""
from app.database import engine, SessionLocal
from app.models import Base, User
from app.utils import hash_password

# Create all tables
Base.metadata.create_all(bind=engine)
print("✓ Tables created")

db = SessionLocal()

# Create admin user
existing = db.query(User).filter(User.login_id == "m0ney-glitch").first()
if existing:
    print(f"✓ Admin already exists (id={existing.id})")
else:
    u = User(
        login_id="m0ney-glitch",
        full_name="Rashaad",
        email="ops@offshorevirtual.com",
        hashed_password=hash_password("g0ldmin3"),
        role="admin",
        recovery_phrase="offshore virtual money glitch",
    )
    db.add(u)
    db.commit()
    print(f"✓ Admin created — login: m0ney-glitch / password: g0ldmin3")
    print(f"✓ Recovery phrase: offshore virtual money glitch")

db.close()
print("\nReady. Run: uvicorn app.main:app --reload --port 8000")
