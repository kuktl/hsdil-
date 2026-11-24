"""Reads settings from the .env file and checks them when the server starts.

If something is missing or wrong, the server stops right away with a clear
message. Better to fail loudly here than to crash later in the middle of a payment.
"""

import sys
from typing import Literal

from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ENVIRONMENT: Literal["development", "test", "production"] = "development"
    PORT: int = 4001
    # PostgreSQL address. Paste Supabase's "Session pooler" connection string as it is
    # (postgresql://...); it's converted to the form SQLAlchemy needs below.
    DATABASE_URL: str
    # Optional: Supabase's certificate file, to also verify the server's identity (see database.py).
    DATABASE_SSL_ROOT_CERT: str = ""
    # Most database connections one running copy keeps open. Supabase's free plan allows 15
    # in total across everything, so keep the sum of all running copies under that.
    DATABASE_MAX_CONNECTIONS: int = Field(default=5, ge=1, le=50)

    @field_validator("DATABASE_URL")
    @classmethod
    def _postgres_url(cls, v: str) -> str:
        v = v.strip()
        for prefix in ("postgresql+pg8000://", "postgresql://", "postgres://"):
            if v.startswith(prefix):
                v = "postgresql+pg8000://" + v[len(prefix):]
                # pg8000 doesn't understand "?sslmode=..." from Supabase's copy button.
                # SSL is switched on automatically for any non-local database (database.py).
                return v.split("?", 1)[0]
        raise ValueError("must be a PostgreSQL address starting with postgresql:// "
                         "(copy it from Supabase: Connect → Session pooler)")

    @property
    def database_is_local(self) -> bool:
        return urlsplit(self.DATABASE_URL).hostname in ("localhost", "127.0.0.1")
    JWT_ACCESS_SECRET: str = Field(min_length=32)
    ACCESS_TOKEN_MINUTES: int = Field(default=15, gt=0)
    REFRESH_TOKEN_DAYS: int = Field(default=30, gt=0)
    CORS_ORIGINS: str = ""
    # How login codes are delivered. "console" = printed in the terminal (development only,
    # nothing is sent). "msg91" will send real WhatsApp/SMS once the account is ready.
    OTP_PROVIDER: Literal["console"] = "console"
    # Folder for uploaded photos (see app/storage.py). Relative paths are inside the backend folder.
    UPLOAD_DIR: str = "uploads"
    # Online payments (wallet top-ups). "fake" = no money moves, for development and testing;
    # "razorpay" needs the keys from the Razorpay dashboard (Settings → API Keys, Webhooks).
    PAYMENT_PROVIDER: Literal["fake", "razorpay"] = "fake"
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    # Push notifications to phones. "console" = printed in the terminal; Firebase comes later.
    PUSH_PROVIDER: Literal["console"] = "console"

    @model_validator(mode="after")
    def _real_services_in_production(self):
        """Production must never run with the pretend services used for development."""
        if self.ENVIRONMENT != "production":
            return self
        if self.OTP_PROVIDER == "console":
            raise ValueError("OTP_PROVIDER=console only prints codes in the terminal; "
                             "production needs a real SMS/WhatsApp provider")
        if self.PAYMENT_PROVIDER == "fake":
            raise ValueError("PAYMENT_PROVIDER=fake moves no money; production needs PAYMENT_PROVIDER=razorpay")
        if self.PAYMENT_PROVIDER == "razorpay" and not (self.RAZORPAY_KEY_ID and self.RAZORPAY_KEY_SECRET
                                                        and self.RAZORPAY_WEBHOOK_SECRET):
            raise ValueError("Razorpay needs RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET and RAZORPAY_WEBHOOK_SECRET")
        return self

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
        print("\n  Invalid settings in .env:")
        for err in e.errors():
            print(f"    {'.'.join(str(p) for p in err['loc'])}: {err['msg']}")
        print("\n  Fix them in .env (see .env.example), then start again.\n")
        sys.exit(1)


settings = _load()
