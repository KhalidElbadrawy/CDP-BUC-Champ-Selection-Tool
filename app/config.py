"""Runtime settings, read from environment variables (see .env.example).

Credentials (AI provider keys, SMTP password) are only ever read on the server.
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Minimal .env loader so the app runs without extra dependencies."""
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


class Settings:
    def __init__(self) -> None:
        _load_dotenv()
        e = os.environ.get
        self.db_path = str(BASE_DIR / e("CDP_DB", "data/cdp.sqlite3")) if not os.path.isabs(e("CDP_DB", "")) else e("CDP_DB")
        self.upload_dir = str(BASE_DIR / e("CDP_UPLOAD_DIR", "data/uploads")) if not os.path.isabs(e("CDP_UPLOAD_DIR", "")) else e("CDP_UPLOAD_DIR")
        self.base_url = e("CDP_BASE_URL", "http://localhost:8000").rstrip("/")
        self.lead_email = e("CDP_LEAD_EMAIL", "change.lead@example.gov").lower()
        self.secret_key = e("CDP_SECRET_KEY") or self._dev_secret()

        self._configure_ai(e)

        self.lead_password = e("CDP_LEAD_PASSWORD", "")
        self.smtp_host = e("SMTP_HOST", "")
        self.smtp_port = int(e("SMTP_PORT", "587") or 587)
        self.smtp_user = e("SMTP_USER", "")
        self.smtp_password = e("SMTP_PASSWORD", "")
        self.smtp_from = e("SMTP_FROM", "cdp-champions@example.gov")
        self.smtp_starttls = e("SMTP_STARTTLS", "true").lower() == "true"
        self.email_mode = "live" if self.smtp_host else "demo"

    # ------------------------------------------------------------------ AI provider
    def _configure_ai(self, e) -> None:
        """Which AI service the tool uses, chosen by CDP_AI_PROVIDER:

        anthropic          Claude through the Anthropic API (default)
        openai             OpenAI's API
        azure_openai       an Azure OpenAI resource in the organisation's own Azure tenant
        openai_compatible  a model served inside the organisation's network with an OpenAI-style API
                           (vLLM, Ollama, LiteLLM, LM Studio, Azure AI model endpoints and similar)

        Live AI runs only when CDP_AI_MODE=live and the chosen provider has everything it needs;
        otherwise the tool stays in clearly labelled demo mode."""
        aliases = {"claude": "anthropic", "azure": "azure_openai", "azure-openai": "azure_openai",
                   "local": "openai_compatible", "onprem": "openai_compatible", "on-prem": "openai_compatible",
                   "vllm": "openai_compatible", "ollama": "openai_compatible", "litellm": "openai_compatible",
                   "compatible": "openai_compatible"}
        provider = (e("CDP_AI_PROVIDER", "anthropic") or "anthropic").strip().lower()
        provider = aliases.get(provider, provider)
        self.ai_provider = provider
        self.ai_api_key = ""
        self.ai_base_url = ""
        self.ai_deployment = ""
        self.ai_api_version = ""
        missing: list[str] = []
        if provider == "anthropic":
            key = e("ANTHROPIC_API_KEY", "")
            self.ai_api_key = "" if key == "your_api_key_here" else key
            self.model = e("CDP_MODEL", "") or "claude-sonnet-5-5"
            missing += [] if self.ai_api_key else ["ANTHROPIC_API_KEY"]
        elif provider == "openai":
            self.ai_api_key = e("OPENAI_API_KEY", "")
            self.ai_base_url = (e("OPENAI_BASE_URL", "") or "https://api.openai.com/v1").rstrip("/")
            self.model = e("CDP_MODEL", "")
            missing += ([] if self.ai_api_key else ["OPENAI_API_KEY"]) + ([] if self.model else ["CDP_MODEL"])
        elif provider == "azure_openai":
            self.ai_api_key = e("AZURE_OPENAI_API_KEY", "")
            self.ai_base_url = e("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
            self.ai_deployment = e("AZURE_OPENAI_DEPLOYMENT", "")
            self.ai_api_version = e("AZURE_OPENAI_API_VERSION", "") or "2024-10-21"
            self.model = e("CDP_MODEL", "") or self.ai_deployment
            missing += ([] if self.ai_api_key else ["AZURE_OPENAI_API_KEY"]) + \
                       ([] if self.ai_base_url else ["AZURE_OPENAI_ENDPOINT"]) + \
                       ([] if self.ai_deployment else ["AZURE_OPENAI_DEPLOYMENT"])
        elif provider == "openai_compatible":
            self.ai_api_key = e("CDP_AI_API_KEY", "")          # optional: many internal servers need none
            self.ai_base_url = e("CDP_AI_BASE_URL", "").rstrip("/")
            self.model = e("CDP_MODEL", "")
            missing += ([] if self.ai_base_url else ["CDP_AI_BASE_URL"]) + ([] if self.model else ["CDP_MODEL"])
        else:
            self.model = e("CDP_MODEL", "")
            missing.append("a valid CDP_AI_PROVIDER (anthropic, openai, azure_openai or openai_compatible)")

        # how the reply is kept to the expected JSON: schema (strict structured outputs), json (JSON mode) or prompt
        json_mode = (e("CDP_AI_JSON_MODE", "") or "schema").strip().lower()
        self.ai_json_mode = json_mode if json_mode in ("schema", "json", "prompt") else "schema"
        self.ai_timeout = float(e("CDP_AI_TIMEOUT", "") or 180)
        default_tokens = 8192 if provider == "openai_compatible" else 16000
        self.ai_max_tokens = int(e("CDP_AI_MAX_TOKENS", "") or default_tokens)
        temp = e("CDP_AI_TEMPERATURE", "")
        self.ai_temperature = float(temp) if temp.strip() else None
        self.ai_ca_bundle = e("CDP_AI_CA_BUNDLE", "")            # internal certificate authority for on-prem servers

        requested = e("CDP_AI_MODE", "demo").lower()
        self.ai_missing = missing
        self.ai_mode = "live" if (requested == "live" and not missing) else "demo"
        if self.ai_mode == "live":
            self.ai_mode_reason = f"Live AI assessment enabled: {self.ai_provider_label()}."
        elif requested == "live":
            self.ai_mode_reason = f"CDP_AI_MODE=live was requested but {', '.join(missing)} is missing."
        else:
            self.ai_mode_reason = "CDP_AI_MODE is not set to 'live'."

    def ai_provider_label(self) -> str:
        """Where the AI runs, for the Settings page and logs. Never includes a key."""
        from urllib.parse import urlparse
        host = urlparse(self.ai_base_url).netloc or self.ai_base_url
        if self.ai_provider == "anthropic":
            return f"Anthropic API, model {self.model}"
        if self.ai_provider == "openai":
            return f"OpenAI API, model {self.model}" + ("" if host == "api.openai.com" else f" at {host}")
        if self.ai_provider == "azure_openai":
            return f"Azure OpenAI at {host}, deployment {self.ai_deployment}"
        if self.ai_provider == "openai_compatible":
            return f"model {self.model} on {host}"
        return self.ai_provider

    def ai_data_note(self) -> str:
        """Where evidence goes when live AI runs."""
        return {
            "anthropic": "Evidence (with names, emails and phone numbers removed) is sent to Anthropic.",
            "openai": "Evidence (with names, emails and phone numbers removed) is sent to OpenAI.",
            "azure_openai": "Evidence (with names, emails and phone numbers removed) is sent to your organisation's Azure OpenAI resource.",
            "openai_compatible": "Evidence (with names, emails and phone numbers removed) is sent to your own model server.",
        }.get(self.ai_provider, "")

    def _dev_secret(self) -> str:
        path = Path(self.db_path).parent / ".secret"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(secrets.token_hex(32))
        return path.read_text().strip()


settings = Settings()


def reload_settings() -> Settings:
    global settings
    settings = Settings()
    return settings
