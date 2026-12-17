"""Create your local `.env` step by step (no secrets are ever printed back).

    python scripts/setup_env.py              # interactive
    python scripts/setup_env.py --force      # overwrite an existing .env

It asks ONLY for the two keys that other people give you:
  1) your Gemini API key (from Google AI Studio)
  2) the key the Main Backend gave you for its Categories API (optional)
and GENERATES the keys that YOU give to the Main Backend team.
"""

import argparse
import getpass
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"


def new_key() -> str:
    return secrets.token_urlsafe(48)


def build_env(
    *,
    gemini_key: str,
    backend_url: str,
    backend_api_key: str | None,
    shared_key: bool = False,
    ai_service_key: str | None = None,
    callback_key: str | None = None,
    db_path: str | None = None,
) -> tuple[str, dict[str, str]]:
    """Return (.env text, the keys generated here).

    shared_key=True: the Main Backend insists on ONE key for both directions.
    Then `backend_api_key` is used as AI_SERVICE_API_KEY and BACKEND_API_KEY
    is left unset (the service falls back to it).
    """
    generated: dict[str, str] = {}

    if shared_key:
        if not backend_api_key:
            raise ValueError("shared_key needs the backend's key")
        ai_service_key = backend_api_key
        backend_api_key = None
    elif not ai_service_key:
        ai_service_key = generated["AI_SERVICE_API_KEY"] = new_key()

    if not callback_key:
        callback_key = generated["BACKEND_CALLBACK_API_KEY"] = new_key()

    lines = [
        "# Created by scripts/setup_env.py - NEVER commit or share this file.",
        f"GEMINI_API_KEY={gemini_key}",
        f"AI_SERVICE_API_KEY={ai_service_key}",
        f"BACKEND_CALLBACK_API_KEY={callback_key}",
    ]

    if backend_api_key:
        lines.append(f"BACKEND_API_KEY={backend_api_key}")

    lines.append(f"BACKEND_BASE_URL={backend_url.rstrip('/')}")

    if db_path:
        lines.append(f"CONVERSATION_DB_PATH={db_path}")

    return "\n".join(lines) + "\n", generated


def ask(prompt: str, *, secret: bool = False, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    reader = getpass.getpass if secret else input
    value = reader(f"{prompt}{suffix}: ").strip()
    return value or default


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    if ENV_PATH.exists() and not args.force:
        print(f"{ENV_PATH} already exists. Use --force to overwrite it.")
        return 1

    print("== Gemini ==")
    gemini = ask("Paste your NEW Gemini API key (hidden while typing)", secret=True)
    if not gemini:
        print("A Gemini key is required.")
        return 1

    print("\n== Main Backend ==")
    url = ask("Main Backend base URL", default="https://el-hirfawy-backend.vercel.app")
    backend_key = ask(
        "The key the Backend team gave you for the Categories API "
        "(Enter to skip for now)",
        secret=True,
    )

    shared = False
    if backend_key:
        answer = ask(
            "Did the Backend team ask you to use this SAME key in both "
            "directions? (y/N)",
            default="n",
        )
        shared = answer.lower().startswith("y")

    text, generated = build_env(
        gemini_key=gemini,
        backend_url=url,
        backend_api_key=backend_key or None,
        shared_key=shared and bool(backend_key),
    )

    ENV_PATH.write_text(text, encoding="utf-8")
    print(f"\n.env written to {ENV_PATH}")

    if generated:
        print("\nGive these to the MAIN BACKEND team (they are NOT in git):")
        for name, value in generated.items():
            print(f"  {name} = {value}")
        print("\nRole of each key:")
        print("  AI_SERVICE_API_KEY       -> Backend sends it to Python as header x-api-key")
        print("  BACKEND_CALLBACK_API_KEY -> Backend sends it on status callbacks as")
        print("                              header x-backend-callback-key")

    print("\nNext: python scripts/check_integrations.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
