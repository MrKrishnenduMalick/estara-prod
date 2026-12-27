"""First-time setup: writes the .env files with fresh random secrets. Needs only Python 3.

    python3 scripts/setup.py                 create .env, backend/.env and frontend/.env.local
    python3 scripts/setup.py --public-url https://name.trycloudflare.com
                                             change only the public address
    python3 scripts/setup.py --check         say what is still missing

Existing files are never overwritten, so running it twice is safe."""

from __future__ import annotations

import argparse
import os
import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACK, TOP, WEB = ROOT / "backend/.env", ROOT / ".env", ROOT / "frontend/.env.local"


def put(text: str, key: str, value: str) -> str:
    new, n = re.subn(rf"(?m)^{key}=.*$", lambda _: f"{key}={value}", text)
    return new if n else text.rstrip("\n") + f"\n{key}={value}\n"


def private(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o600)
    print("wrote", path.relative_to(ROOT))


def read(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    pairs = (x.split("=", 1) for x in path.read_text(encoding="utf-8").splitlines() if "=" in x)
    return {k.strip(): v.strip() for k, v in pairs if not k.startswith("#")}


def create() -> None:
    if BACK.exists() or TOP.exists():
        print("Settings already exist; nothing was changed. Delete backend/.env and .env to start")
        print("again (saved credentials then cannot be read any more).")
        return
    app, owner = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    admin = secrets.token_urlsafe(12)
    text = (ROOT / "backend/.env.example").read_text(encoding="utf-8")
    text = text.replace("CHANGE-ME-APP", app).replace("CHANGE-ME-OWNER", owner)
    for key in ("SESSION_SECRET", "SECRETS_ENCRYPTION_KEY", "INTERNAL_SECRET"):
        text = put(text, key, secrets.token_urlsafe(48))
    text = put(text, "SEED_ADMIN_PASSWORD", admin)
    private(BACK, text)
    private(
        TOP,
        "# Read by docker compose. The passwords match backend/.env.\n"
        f"DB_APP_PASSWORD={app}\nDB_OWNER_PASSWORD={owner}\n"
        "NEXT_PUBLIC_API_URL=http://localhost:8080\n",
    )
    if not WEB.exists():
        private(WEB, "NEXT_PUBLIC_API_URL=http://localhost:8080\n")
    print("\nNext:  docker compose up -d --build")
    print("Then open http://localhost:3080/login and sign in:")
    print(f"  owner@estara-demo.com   {admin}")
    print("The password is also in backend/.env (SEED_ADMIN_PASSWORD).")


def public_url(url: str) -> None:
    url = url.strip().rstrip("/")
    if not re.match(r"^https://[^\s/]+$", url):
        raise SystemExit("Give an https address without a path, for example https://x.example.com")
    if not BACK.exists():
        raise SystemExit("Run python3 scripts/setup.py first")
    private(BACK, put(BACK.read_text(encoding="utf-8"), "PUBLIC_BASE_URL", url))
    print("Restart the API (docker compose up -d --force-recreate api worker), then in the")
    print("dashboard: Integrations > Dograh > Set up the agent again.")


def check() -> int:
    e, bad = read(BACK), []
    if not e:
        bad.append("backend/.env is missing: run python3 scripts/setup.py")
    for key in ("SESSION_SECRET", "SECRETS_ENCRYPTION_KEY"):
        if e and len(e.get(key, "")) < 32:
            bad.append(f"{key} must have at least 32 characters")
    if "CHANGE-ME" in e.get("DATABASE_URL", "") + e.get("MIGRATION_DATABASE_URL", ""):
        bad.append("The database passwords are still placeholders")
    if e.get("AUTH_MODE") == "supabase" and not (
        e.get("SUPABASE_URL") and e.get("SUPABASE_ANON_KEY")
    ):
        bad.append("AUTH_MODE=supabase needs SUPABASE_URL and SUPABASE_ANON_KEY")
    if e and not e.get("PUBLIC_BASE_URL"):
        print("NOTE PUBLIC_BASE_URL is empty: fine until you connect Dograh")
    for b in bad:
        print("MISSING", b)
    print("Settings look complete" if not bad else f"{len(bad)} thing(s) to fix")
    return 1 if bad else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--public-url")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if a.check:
        raise SystemExit(check())
    if a.public_url:
        public_url(a.public_url)
    else:
        create()
