"""Put the backend online on Google Cloud Run (Mumbai), next to the Supabase database.

    python -m scripts.deploy init      # once: writes .env.cloud from .env (fresh JWT secret)
    python -m scripts.deploy setup     # once per Google Cloud project: services + server account
    python -m scripts.deploy deploy    # every release: checks, migrations, keys, upload, health

Everything comes from .env.cloud, including which Google project and account to use, so a
deploy can never land in some other project that gcloud happens to point at. .env.cloud is
git-ignored and never uploaded: keys go to Secret Manager (kept in Mumbai), the rest become
plain settings on the server.
"""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # Windows consoles default to cp1252

CLOUD_FILE = Path(".env.cloud")
LOCAL_FILE = Path(".env")

# Read by this script only; never sent to the server.
DEPLOY_KEYS = ("GCP_PROJECT", "GCP_ACCOUNT", "GCP_REGION", "SERVICE_NAME", "MIN_INSTANCES")
# Stored in Secret Manager instead of as plain settings.
SECRET_KEYS = (
    "DATABASE_URL",
    "JWT_ACCESS_SECRET",
    "SUPABASE_SERVICE_KEY",
    "MSG91_AUTH_KEY",
    "RAZORPAY_KEY_SECRET",
    "RAZORPAY_WEBHOOK_SECRET",
)
# Cloud Run sets PORT itself.
RESERVED_KEYS = ("PORT",)
# Copied from .env by "init": the same database, bucket and providers as the laptop.
COPIED_KEYS = (
    "DATABASE_URL",
    "DATABASE_SSL_ROOT_CERT",
    "SITE_URL",
    "SUPPORT_EMAIL",
    "BUSINESS_NAME",
    "BUSINESS_ADDRESS",
    "SUPPORT_PHONE",
    "GRIEVANCE_OFFICER",
    "OTP_PROVIDER",
    "MSG91_AUTH_KEY",
    "MSG91_TEMPLATE_ID",
    "PAYMENT_PROVIDER",
    "RAZORPAY_KEY_ID",
    "RAZORPAY_KEY_SECRET",
    "RAZORPAY_WEBHOOK_SECRET",
    "SUPABASE_URL",
    "SUPABASE_SERVICE_KEY",
    "SUPABASE_BUCKET",
    "REVIEW_LOGINS",
)

# Used by "init" when .env doesn't set them.
STAGING_DEFAULTS = {"OTP_PROVIDER": "console", "PAYMENT_PROVIDER": "fake", "SUPABASE_BUCKET": "haldi-private"}

# Server size. Each server keeps DATABASE_MAX_CONNECTIONS (5) database connections and the
# Supabase free pooler allows about 15 in all, so at most 2 servers (the laptop needs some too).
MAX_INSTANCES = 2
SERVER_FLAGS = [
    "--cpu=1",
    "--memory=512Mi",
    "--concurrency=40",
    f"--max-instances={MAX_INSTANCES}",
    "--timeout=120",
    "--cpu-boost",
    "--allow-unauthenticated",  # the app and website call it directly; the API checks logins itself
]
APIS = ("run", "cloudbuild", "artifactregistry", "secretmanager")


def say(message: str) -> None:
    print(f"\n» {message}", flush=True)


def stop(message: str) -> None:
    print(f"\n  ✖ {message}\n", file=sys.stderr)
    sys.exit(1)


class Cloud:
    """gcloud, always with the project and account from .env.cloud."""

    def __init__(self, cfg: dict[str, str]):
        self.exe = shutil.which("gcloud") or stop("gcloud is not installed (cloud.google.com/sdk)")
        self.project = cfg.get("GCP_PROJECT") or stop("Set GCP_PROJECT in .env.cloud (the Haldi project ID).")
        self.account = cfg.get("GCP_ACCOUNT", "")
        self.region = cfg.get("GCP_REGION") or "asia-south1"
        self.service = cfg.get("SERVICE_NAME") or "haldi-api"
        self.server_account = f"{self.service}@{self.project}.iam.gserviceaccount.com"

    def run(self, *args: str, input: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess:
        cmd = [self.exe, *args, f"--project={self.project}", "--quiet"]
        if self.account:
            cmd.append(f"--account={self.account}")
        result = subprocess.run(cmd, input=input, capture_output=input is not None or not check)
        if check and result.returncode != 0:
            if result.stderr:
                print(result.stderr.decode(errors="replace"), file=sys.stderr)
            stop(f"gcloud {' '.join(args[:3])} failed (see above).")
        return result

    def output(self, *args: str) -> str | None:
        result = self.run(*args, check=False)
        return result.stdout.decode().strip() if result.returncode == 0 else None


def read_cloud_file() -> dict[str, str]:
    if not CLOUD_FILE.exists():
        stop("No .env.cloud yet. Run: python -m scripts.deploy init")
    return {k: (v or "") for k, v in dotenv_values(CLOUD_FILE).items()}


def init(_args) -> None:
    if CLOUD_FILE.exists():
        stop(".env.cloud already exists. Edit it, or delete it to start again.")
    local = {k: (v or "") for k, v in dotenv_values(LOCAL_FILE).items()}
    url = local.get("DATABASE_URL", "")
    if "localhost" in url or "127.0.0.1" in url:
        stop(".env points at a database on this laptop; the server needs the Supabase one.")
    copied = "\n".join(f"{k}={local.get(k) or STAGING_DEFAULTS.get(k, '')}" for k in COPIED_KEYS)
    CLOUD_FILE.write_text(
        f"""# Settings for the online server. Used by: python -m scripts.deploy
# NEVER commit or share this file. Keys go to Google Secret Manager, not into the server image.

# Google Cloud: the Haldi project (GCP console > project picker) and your login for it.
GCP_PROJECT=
GCP_ACCOUNT=
GCP_REGION=asia-south1
SERVICE_NAME=haldi-api
# 0 = costs nothing when idle, but the first request after a quiet spell waits ~5 s.
# 1 = always ready (about Rs 1,000-1,500 a month). Use 1 from launch day.
MIN_INSTANCES=0

# staging = online test server (test OTP codes and test payments allowed).
# production = real users (needs real OTP, Razorpay and the Grievance Officer's name).
ENVIRONMENT=staging
# Browser addresses allowed to call the API: the admin dashboard and the website.
CORS_ORIGINS=https://haldi-matrimony.vercel.app,https://haldimatrimony.com,https://www.haldimatrimony.com
JWT_ACCESS_SECRET={secrets.token_hex(48)}
DATABASE_MAX_CONNECTIONS=5
STORAGE_PROVIDER=supabase
STORAGE_CACHE_MB=64
ADMIN_RECHECK_SECONDS=30

{copied}
""",
        encoding="utf-8",
    )
    print(f"\n  ✔ Wrote {CLOUD_FILE} with a new login secret. Fill in GCP_PROJECT and GCP_ACCOUNT next.\n")


def setup(_args) -> None:
    cloud = Cloud(read_cloud_file())
    say(f"Turning on Cloud Run, Cloud Build, Artifact Registry and Secret Manager in {cloud.project}")
    cloud.run("services", "enable", *(f"{api}.googleapis.com" for api in APIS))

    say(f"Server account {cloud.server_account}")
    if cloud.output("iam", "service-accounts", "describe", cloud.server_account) is None:
        cloud.run("iam", "service-accounts", "create", cloud.service, "--display-name=Haldi API server")
    # The server may read the keys, and nothing else in the project.
    cloud.run(
        "projects", "add-iam-policy-binding", cloud.project,
        f"--member=serviceAccount:{cloud.server_account}",
        "--role=roles/secretmanager.secretAccessor", "--condition=None",
    )  # fmt: skip

    # New projects: Cloud Build runs as the default compute account, which needs this role.
    number = cloud.output("projects", "describe", cloud.project, "--format=value(projectNumber)")
    if number:
        cloud.run(
            "projects", "add-iam-policy-binding", cloud.project,
            f"--member=serviceAccount:{number}-compute@developer.gserviceaccount.com",
            "--role=roles/run.builder", "--condition=None",
        )  # fmt: skip
    print("\n  ✔ Project ready. Next: python -m scripts.deploy deploy\n")


def check_and_migrate(server_env: dict[str, str]) -> None:
    """Load the server's settings here first (a bad value stops the deploy, not the live server),
    then bring the database up to date once, before any new server starts."""
    say("Checking the server settings and updating the database schema")
    env = {**os.environ, **server_env, "NO_COLOR": "1"}
    if subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env).returncode != 0:
        stop("Settings check or database migration failed (see above). Nothing was deployed.")


def push_secrets(cloud: Cloud, values: dict[str, str]) -> list[str]:
    say("Saving keys in Secret Manager (Mumbai)")
    mounts = []
    for key, value in values.items():
        name = "haldi-" + key.lower().replace("_", "-")
        current = cloud.run("secrets", "versions", "access", "latest", f"--secret={name}", check=False)
        if current.returncode != 0 and cloud.output("secrets", "describe", name) is None:
            cloud.run("secrets", "create", name, "--replication-policy=user-managed", f"--locations={cloud.region}")
        if current.returncode != 0 or current.stdout != value.encode():
            cloud.run("secrets", "versions", "add", name, "--data-file=-", input=value.encode())
            print(f"  {key}: updated")
        else:
            print(f"  {key}: unchanged")
        mounts.append(f"{key}={name}:latest")
    return mounts


def deploy(_args) -> None:
    cfg = read_cloud_file()
    cloud = Cloud(cfg)
    server_env = {k: v for k, v in cfg.items() if k not in DEPLOY_KEYS + RESERVED_KEYS}
    secret_values = {k: v for k, v in server_env.items() if k in SECRET_KEYS and v}
    plain = {k: v for k, v in server_env.items() if k not in SECRET_KEYS and v != ""}
    min_instances = cfg.get("MIN_INSTANCES") or "0"

    check_and_migrate(server_env)
    mounts = push_secrets(cloud, secret_values)

    say(f"Building and starting {cloud.service} in {cloud.region} ({plain.get('ENVIRONMENT')}), 3-5 minutes")
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
        json.dump(plain, f)  # JSON is valid YAML, and quotes every value safely
        env_file = f.name
    try:
        cloud.run(
            "run", "deploy", cloud.service, "--source=.", f"--region={cloud.region}",
            f"--service-account={cloud.server_account}", f"--min-instances={min_instances}",
            *SERVER_FLAGS, f"--env-vars-file={env_file}", f"--set-secrets={','.join(mounts)}",
        )  # fmt: skip
    finally:
        os.unlink(env_file)

    url = cloud.output(
        "run", "services", "describe", cloud.service, f"--region={cloud.region}", "--format=value(status.url)"
    )  # fmt: skip
    if not url:
        stop("Deployed, but couldn't read the service address.")
    say(f"Checking {url}/health")
    for _attempt in range(5):
        try:
            started = time.perf_counter()
            r = httpx.get(f"{url}/health", timeout=30)
            if r.status_code == 200:
                print(f"  ✔ {r.json()} in {time.perf_counter() - started:.1f} s")
                break
            print(f"  status {r.status_code}, retrying...")
        except httpx.HTTPError as e:
            print(f"  {type(e).__name__}, retrying...")
        time.sleep(5)
    else:
        stop("The server didn't answer /health. Logs: GCP console > Cloud Run > haldi-api > Logs")
    print(f"\n  ✔ Live at {url}\n    API: {url}/api/v1   Docs: {url}/docs\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("init", "setup", "deploy"))
    args = parser.parse_args()
    {"init": init, "setup": setup, "deploy": deploy}[args.step](args)


if __name__ == "__main__":
    main()
