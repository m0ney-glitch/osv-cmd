from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///osv.db"
    SECRET_KEY: str = "osv-change-me"
    JWT_SECRET_KEY: str = "osv-jwt-change-me"
    DEEPSEEK_API_KEY: Optional[str] = None
    ADMIN_EMAIL: str = "ops@offshorevirtual.com"
    ADMIN_PASSWORD: str = "g0ldmin3"
    ENVIRONMENT: str = "development"
    TELEGRAM_BOT_TOKEN: Optional[str] = None
    TELEGRAM_CHAT_ID: Optional[str] = None

    class Config:
        env_file = ".env"


settings = Settings()
