"""Application settings, read from the environment (and .env) and validated at startup."""

import sys
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ENVIRONMENT: Literal["development", "test", "production"] = "development"
    PORT: int = 4001
    CORS_ORIGINS: str = ""

    # Database
    DATABASE_URL: str
    DATABASE_SSL_ROOT_CERT: str = ""  # optional CA file to verify the server certificate
    DATABASE_MAX_CONNECTIONS: int = Field(default=5, ge=1, le=50)  # per process; Supabase free tier allows 15

    # Auth
    JWT_ACCESS_SECRET: str = Field(min_length=32)
    ACCESS_TOKEN_MINUTES: int = Field(default=15, gt=0)
    REFRESH_TOKEN_DAYS: int = Field(default=30, gt=0)

    # External services ("console" / "fake" are development stand-ins)
    OTP_PROVIDER: Literal["console"] = "console"
    PUSH_PROVIDER: Literal["console"] = "console"
    PAYMENT_PROVIDER: Literal["fake", "razorpay"] = "fake"
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    UPLOAD_DIR: str = "uploads"

    @field_validator("DATABASE_URL")
    @classmethod
    def _postgres_url(cls, v: str) -> str:
        """Accept the URI as copied from Supabase and use the pg8000 driver.

        Query parameters such as sslmode are dropped: pg8000 rejects them, and TLS is
        configured in app.database instead.
        """
        v = v.strip()
        for prefix in ("postgresql+pg8000://", "postgresql://", "postgres://"):
            if v.startswith(prefix):
                return ("postgresql+pg8000://" + v[len(prefix) :]).split("?", 1)[0]
        raise ValueError("must be a PostgreSQL URL starting with postgresql://")

    @model_validator(mode="after")
    def _real_services_in_production(self):
        if self.ENVIRONMENT != "production":
            return self
        if self.OTP_PROVIDER == "console":
            raise ValueError("OTP_PROVIDER=console is for development only")
        if self.PAYMENT_PROVIDER == "fake":
            raise ValueError("PAYMENT_PROVIDER=fake is for development only")
        if not (self.RAZORPAY_KEY_ID and self.RAZORPAY_KEY_SECRET and self.RAZORPAY_WEBHOOK_SECRET):
            raise ValueError("RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET and RAZORPAY_WEBHOOK_SECRET are required")
        return self

    @property
    def database_is_local(self) -> bool:
        return urlsplit(self.DATABASE_URL).hostname in ("localhost", "127.0.0.1")

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"


def _load() -> Settings:
    try:
        return Settings()  # type: ignore[call-arg]
    except ValidationError as e:
        print("\n  Invalid settings (.env or environment):")
        for err in e.errors():
            print(f"    {'.'.join(str(p) for p in err['loc'])}: {err['msg']}")
        print("\n  See .env.example.\n")
        sys.exit(1)


settings = _load()
