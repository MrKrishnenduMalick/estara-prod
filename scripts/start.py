"""One-command local start for ESTARA.

Run from any directory:
    python scripts/start.py

Creates fresh local secrets on first run, starts the ESTARA Docker services, and waits for the API.
Dograh is intentionally left alone; it runs beside ESTARA and is connected from the dashboard.
"""

from __future__ import annotations

import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOP_ENV = ROOT / ".env"
BACKEND_ENV = ROOT / "backend" / ".env"
API_HEALTH = "http://127.0.0.1:8080/api/health/live"


def run(command: list[str]) -> None:
    # Commands are fixed internal Docker/setup invocations, never user-provided input.\n    subprocess.run(command, cwd=ROOT, check=True)  # noqa: S603


def main() -> int:
    if not TOP_ENV.exists() and not BACKEND_ENV.exists():
        print("[ESTARA] First run: creating private local settings and passwords.")
        run([sys.executable, str(ROOT / "scripts" / "setup.py")])
    elif not TOP_ENV.exists() or not BACKEND_ENV.exists():
        print("[ESTARA] Setup is incomplete: .env and backend/.env must both exist.")
        print(
            "[ESTARA] Restore the missing file from your secure backup; "
            "do not regenerate secrets."
        )
        return 1

    try:
        run(["docker", "compose", "version"])
        print("[ESTARA] Starting database, API, worker and dashboard...")
        run(["docker", "compose", "up", "-d", "--build"])
    except FileNotFoundError:
        print("[ESTARA] Docker was not found. Install and start Docker Desktop, then retry.")
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"[ESTARA] Docker command failed (exit {exc.returncode}).")
        return exc.returncode or 1

    print("[ESTARA] Waiting for the API health check...")
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(API_HEALTH, timeout=3) as response:
                if response.status == 200:
                    print("[ESTARA] Ready.")
                    print("Dashboard: http://localhost:3080/login")
                    print("API:       http://localhost:8080")
                    print(
                        "Dograh:    start your existing Dograh service separately, "
                        "then connect it in Integrations."
                    )
                    print(
                        "Sign-in:   owner email and password are configured in backend/.env "
                        "(SEED_ADMIN_EMAIL / SEED_ADMIN_PASSWORD)."
                    )
                    return 0
        except (OSError, urllib.error.URLError):
            time.sleep(3)

    print("[ESTARA] The API did not become healthy within five minutes.")
    print("[ESTARA] Check details with: docker compose logs --tail=100 api")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
