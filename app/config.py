import sys
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "staging" is the online test server: locked down like production, but it may still use the
    # stand-in OTP (code shown in the app) and test payments until the real keys arrive.
    ENVIRONMENT: Literal["development", "test", "staging", "production"] = "development"
    PORT: int = 4001
    CORS_ORIGINS: str = ""
    SITE_URL: str = "https://haldimatrimony.com"
    SUPPORT_EMAIL: str = "support@haldimatrimony.com"
    # Shown on the Contact, Privacy and Refund pages. Razorpay and the app stores check that a
    # business name, address and phone are published; production refuses to start without them.
    BUSINESS_NAME: str = ""
    BUSINESS_ADDRESS: str = ""
    SUPPORT_PHONE: str = ""
    # India's DPDP Act asks for a named contact for privacy complaints.
    GRIEVANCE_OFFICER: str = ""

    DATABASE_URL: str
    DATABASE_SSL_ROOT_CERT: str = ""
    DATABASE_MAX_CONNECTIONS: int = Field(default=5, ge=1, le=50)

    JWT_ACCESS_SECRET: str = Field(min_length=32)
    ACCESS_TOKEN_MINUTES: int = Field(default=15, gt=0)
    REFRESH_TOKEN_DAYS: int = Field(default=30, gt=0)
    # How often an admin's access is re-checked, so a removed admin is locked out this fast.
    ADMIN_RECHECK_SECONDS: int = Field(default=30, ge=0, le=900)

    OTP_PROVIDER: Literal["console", "otpdev", "msg91"] = "console"
    # OTP.dev: the API key, the message template (it must contain {code}) and the sender name shown.
    OTPDEV_API_KEY: str = ""
    OTPDEV_TEMPLATE_ID: str = ""
    OTPDEV_SENDER: str = "OTP Dev"
    MSG91_AUTH_KEY: str = ""
    MSG91_TEMPLATE_ID: str = ""
    PUSH_PROVIDER: Literal["console"] = "console"
    PAYMENT_PROVIDER: Literal["fake", "razorpay"] = "fake"
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    # Where photos, horoscopes and ID proofs are kept: "local" (UPLOAD_DIR) or a private
    # Supabase Storage bucket. Servers need "supabase": their own disk is wiped on every deploy.
    STORAGE_PROVIDER: Literal["local", "supabase"] = "local"
    UPLOAD_DIR: str = "uploads"
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_KEY: str = ""
    SUPABASE_BUCKET: str = "haldi-private"
    # Recently read files kept in memory, so popular photos don't go back to storage (0 = off).
    STORAGE_CACHE_MB: int = Field(default=64, ge=0, le=2048)
    # App-store reviewers can't receive our SMS. "phone:code,phone:code" logs those numbers in
    # with a fixed code and sends no SMS. Use numbers nobody owns, and only these accounts.
    REVIEW_LOGINS: str = ""

    @field_validator("SUPABASE_URL")
    @classmethod
    def _supabase_project_url(cls, v: str) -> str:
        """Keep only https://<project>.supabase.co, so a URL copied with /rest/v1 on the end still works."""
        if not v.strip():
            return ""
        parts = urlsplit(v.strip())
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("must look like https://<project-id>.supabase.co")
        return f"https://{parts.netloc}"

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
        otpdev_ready = self.OTPDEV_API_KEY and self.OTPDEV_TEMPLATE_ID and self.OTPDEV_SENDER
        if self.OTP_PROVIDER == "otpdev" and not otpdev_ready:
            raise ValueError("OTP_PROVIDER=otpdev requires OTPDEV_API_KEY, OTPDEV_TEMPLATE_ID and OTPDEV_SENDER")
        if self.OTP_PROVIDER == "msg91" and not (self.MSG91_AUTH_KEY and self.MSG91_TEMPLATE_ID):
            raise ValueError("OTP_PROVIDER=msg91 requires MSG91_AUTH_KEY and MSG91_TEMPLATE_ID")
        if self.STORAGE_PROVIDER == "supabase" and not (self.SUPABASE_URL and self.SUPABASE_SERVICE_KEY):
            raise ValueError("STORAGE_PROVIDER=supabase requires SUPABASE_URL and SUPABASE_SERVICE_KEY")
        if not self.is_server:
            return self
        if self.STORAGE_PROVIDER == "local":
            raise ValueError("STORAGE_PROVIDER=local is for development only (a server's disk is wiped on deploy)")
        if not self.cors_origins:
            raise ValueError("CORS_ORIGINS must list the admin dashboard's address")
        if self.ENVIRONMENT == "staging":
            return self
        if self.OTP_PROVIDER == "console":
            raise ValueError("OTP_PROVIDER=console is for development only")
        if self.PAYMENT_PROVIDER == "fake":
            raise ValueError("PAYMENT_PROVIDER=fake is for development only")
        if not (self.RAZORPAY_KEY_ID and self.RAZORPAY_KEY_SECRET and self.RAZORPAY_WEBHOOK_SECRET):
            raise ValueError("RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET and RAZORPAY_WEBHOOK_SECRET are required")
        published = ("BUSINESS_NAME", "BUSINESS_ADDRESS", "SUPPORT_PHONE", "GRIEVANCE_OFFICER")
        missing = [k for k in published if not getattr(self, k)]
        if missing:
            raise ValueError(f"{', '.join(missing)} must be set: they are published on the Contact page")
        return self

    @property
    def database_is_local(self) -> bool:
        return urlsplit(self.DATABASE_URL).hostname in ("localhost", "127.0.0.1")

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def review_logins(self) -> dict[str, str]:
        pairs = (p.split(":", 1) for p in self.REVIEW_LOGINS.split(",") if ":" in p)
        return {phone.strip(): code.strip() for phone, code in pairs if phone.strip() and len(code.strip()) == 6}

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"

    @property
    def is_server(self) -> bool:
        """Running online (staging or production) rather than on a developer's laptop."""
        return self.ENVIRONMENT in ("staging", "production")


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
