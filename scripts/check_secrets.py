"""Fail if anything that looks like a credential, or a private file, is in the project.

    python3 scripts/check_secrets.py [folder]"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1])
SKIP = {".git", "node_modules", ".next", "out", ".venv", "venv", "__pycache__"}
PATTERNS = {
    "Groq key": r"gsk_[A-Za-z0-9]{40,}",
    "OpenAI key": r"sk-(?:proj-)?[A-Za-z0-9_-]{32,}",
    "Google key": r"AIza[0-9A-Za-z_-]{35}",
    "AWS key": r"AKIA[0-9A-Z]{16}",
    "Twilio secret": r"\bSK[0-9a-f]{32}\b",
    "Meta token": r"EAA[A-Za-z0-9]{60,}",
    "GitHub token": r"gh[pousr]_[A-Za-z0-9]{36,}",
    "Slack token": r"xox[abpr]-[0-9A-Za-z-]{20,}",
    "Private key": r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
    "Signed token": r"eyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}",
    "ESTARA token": r"est_(?:dograh|tts)_[A-Za-z0-9_-]{30,}",
}
FILES = re.compile(r"^\.env(?!\.example$)|\.(pem|p12|pfx|key|sqlite3?|dump)$|^id_(rsa|ed25519)$")
found = []
for p in ROOT.rglob("*"):
    if not p.is_file() or SKIP & set(p.relative_to(ROOT).parts):
        continue
    if FILES.search(p.name) and "--allow-env" not in sys.argv:
        found.append(f"{p.relative_to(ROOT)}: private file")
        continue
    if p.stat().st_size > 20_000_000:
        continue
    text = p.read_text(encoding="utf-8", errors="ignore")
    for name, pattern in PATTERNS.items():
        for m in re.finditer(pattern, text):
            found.append(f"{p.relative_to(ROOT)}:{text.count(chr(10), 0, m.start()) + 1}: {name}")
print("\n".join(found) if found else "No credentials found")
raise SystemExit(1 if found else 0)
