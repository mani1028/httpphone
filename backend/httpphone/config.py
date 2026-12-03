import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def whole(raw: str, name: str, low: int, high: int) -> int:
    try:
        number = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a whole number") from error
    if not low <= number <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return number


DEFAULT_DB = "data/httpphone.sqlite3"
LEGACY_DB = "data/connect.sqlite3"


def database_path(configured: str) -> str:
    """The configured path, or the default. An install that predates the rename keeps its existing file."""
    if configured:
        return configured
    if not Path(DEFAULT_DB).exists() and Path(LEGACY_DB).exists():
        return LEGACY_DB
    return DEFAULT_DB


def address(value: str, schemes: set[str]) -> str:
    if not value:
        return value
    parts = urlsplit(value)
    if parts.scheme not in schemes or not parts.hostname or parts.username or parts.query or parts.fragment:
        raise ValueError("Invalid integration URL")
    return value.rstrip("/")


@dataclass(frozen=True)
class Settings:
    db: str
    bootstrap: dict[str, str]
    live_workspace: str
    # Workspaces that may use Android Local Server on this server.
    # None = all workspaces; empty = only live_workspace (when set).
    cloud_workspaces: frozenset[str] | None
    sms_url: str
    sms_user: str
    sms_pass: str
    public_url: str
    webhook_url: str
    webhook_secret: str
    max_per_minute: int
    android_webhook_secret: str = ""

    otp_secret: str = ""
    # Deployment hardening and data lifecycle (all optional).
    trust_proxy: int = 0          # reverse-proxy hops whose X-Forwarded-* headers are believed
    require_https: bool = False   # refuse API traffic that did not arrive over HTTPS
    data_key: str = ""            # Fernet key; encrypts webhook secrets and stored message text
    retention_days: int = 30      # how long job history and recipient numbers are kept
    consent_retention_days: int = 730  # consent records unchanged for this long expire (0 = keep)
    message_text_days: int = 30   # days message/call text stays viewable in the portal (0 = clear when a job finishes)
    backup_dir: str = ""          # automatic backups go here (default: "backups" beside the database)
    backup_keep: int = 7          # automatic backups kept
    backup_hours: int = 0         # automatic backup interval in hours; the server default is 24, 0 turns it off
    web_calls: bool = True        # allow the browser "web call" voice route (no telecom provider needed)
    web_call_seconds: int = 600   # longest a web call may last
    web_call_max: int = 5         # web calls that may be live at once on this gateway
    voice_ai_key: str = ""        # server-side key of the real-time speech model used by the "assistant" web agent
    voice_model: str = "gpt-realtime-2.1"
    voice_voice: str = "marin"
    voice_instructions: str = ""  # what the assistant agent is told; empty uses a short polite default
    android_store_url: str = ""  # approved public listing on PhonePe Appstore
    android_test_apk: bool = False
    bluetooth_ai_port: int = 0
    bluetooth_ai_secret: str = ""

    @classmethod
    def load(cls):
        get = os.environ.get
        bootstrap = json.loads(get("HTTPPHONE_ADMIN_KEYS", "{}"))
        if not isinstance(bootstrap, dict) or any(
            not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name)
            or not isinstance(key, str) or not 32 <= len(key) <= 256
            for name, key in bootstrap.items()
        ):
            raise ValueError("HTTPPHONE_ADMIN_KEYS must map workspace slugs to secrets of at least 32 characters")
        if len(set(bootstrap.values())) != len(bootstrap):
            raise ValueError("Bootstrap secrets must be unique")
        live_workspace = get("HTTPPHONE_LIVE_WORKSPACE", "")
        if live_workspace and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", live_workspace):
            raise ValueError("HTTPPHONE_LIVE_WORKSPACE must be a workspace slug: lowercase letters, digits and dashes")
        cloud_raw = get("HTTPPHONE_CLOUD_WORKSPACES", "").strip()
        if cloud_raw == "*":
            cloud_workspaces = None
        elif cloud_raw:
            parts = [item.strip() for item in cloud_raw.split(",") if item.strip()]
            for item in parts:
                if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", item):
                    raise ValueError("HTTPPHONE_CLOUD_WORKSPACES entries must be workspace slugs")
            cloud_workspaces = frozenset(parts)
        elif live_workspace:
            cloud_workspaces = frozenset([live_workspace])
        else:
            cloud_workspaces = frozenset()
        settings = cls(
            database_path(get("HTTPPHONE_DB", "")), bootstrap, live_workspace, cloud_workspaces,
            address(get("HTTPPHONE_SMS_URL", ""), {"http", "https"}),
            get("HTTPPHONE_SMS_USER", ""), get("HTTPPHONE_SMS_PASS", ""),
            address(get("HTTPPHONE_PUBLIC_URL", ""), {"https"}),
            address(get("HTTPPHONE_WEBHOOK_URL", ""), {"https"}), get("HTTPPHONE_WEBHOOK_SECRET", ""),
            int(get("HTTPPHONE_LIMIT_PER_MINUTE", "15")), get("HTTPPHONE_ANDROID_WEBHOOK_SECRET", ""),
            get("HTTPPHONE_OTP_SECRET", ""),
            whole(get("HTTPPHONE_TRUST_PROXY", "0"), "HTTPPHONE_TRUST_PROXY", 0, 5),
            get("HTTPPHONE_REQUIRE_HTTPS", "").lower() in {"1", "true", "yes", "on"},
            get("HTTPPHONE_DATA_KEY", ""),
            whole(get("HTTPPHONE_RETENTION_DAYS", "30"), "HTTPPHONE_RETENTION_DAYS", 1, 365),
            whole(get("HTTPPHONE_CONSENT_RETENTION_DAYS", "730"), "HTTPPHONE_CONSENT_RETENTION_DAYS", 0, 3650),
            whole(get("HTTPPHONE_MESSAGE_TEXT_DAYS", "30"), "HTTPPHONE_MESSAGE_TEXT_DAYS", 0, 365),
            get("HTTPPHONE_BACKUP_DIR", ""),
            whole(get("HTTPPHONE_BACKUP_KEEP", "7"), "HTTPPHONE_BACKUP_KEEP", 1, 365),
            whole(get("HTTPPHONE_BACKUP_HOURS", "24"), "HTTPPHONE_BACKUP_HOURS", 0, 720),
            get("HTTPPHONE_WEB_CALLS", "1").lower() in {"1", "true", "yes", "on"},
            whole(get("HTTPPHONE_WEB_CALL_SECONDS", "600"), "HTTPPHONE_WEB_CALL_SECONDS", 30, 3600),
            whole(get("HTTPPHONE_WEB_CALL_MAX", "5"), "HTTPPHONE_WEB_CALL_MAX", 1, 100),
            get("HTTPPHONE_VOICE_AI_KEY", ""),
            get("HTTPPHONE_VOICE_MODEL", "gpt-realtime-2.1"),
            get("HTTPPHONE_VOICE_VOICE", "marin"),
            get("HTTPPHONE_VOICE_INSTRUCTIONS", "").strip(),
            address(get("HTTPPHONE_ANDROID_STORE_URL", ""), {"https"}),
            get("HTTPPHONE_ANDROID_TEST_APK", "") == "1",
            whole(get("HTTPPHONE_BLUETOOTH_AI_PORT", "0"), "HTTPPHONE_BLUETOOTH_AI_PORT", 0, 65535),
            get("HTTPPHONE_BLUETOOTH_AI_SECRET", ""),
        )
        if settings.data_key:
            from .vault import Vault
            Vault(settings.data_key)  # fail at startup, not at the first write, when the key is malformed
        if settings.max_per_minute < 1:
            raise ValueError("Rate limit must be positive")
        if settings.webhook_url and (len(settings.webhook_secret) < 32 or not live_workspace):
            raise ValueError("Webhook requires a workspace and a secret of at least 32 characters")
        if len(settings.voice_instructions) > 4000:
            raise ValueError("HTTPPHONE_VOICE_INSTRUCTIONS cannot exceed 4000 characters")
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", settings.voice_model) or not re.fullmatch(r"[a-z]{1,30}", settings.voice_voice):
            raise ValueError("HTTPPHONE_VOICE_MODEL and HTTPPHONE_VOICE_VOICE contain unsupported characters")
        if settings.android_webhook_secret and len(settings.android_webhook_secret) < 32:
            raise ValueError("Android webhook secret must contain at least 32 characters")
        if settings.android_store_url:
            listing = urlsplit(settings.android_store_url)
            if listing.netloc not in {"phonepeappstore.com", "www.phonepeappstore.com", "indusappstore.com", "www.indusappstore.com"} or not listing.path.strip("/"):
                raise ValueError("HTTPPHONE_ANDROID_STORE_URL must be a public PhonePe Appstore listing")
        if settings.bluetooth_ai_port or settings.bluetooth_ai_secret:
            if not (settings.bluetooth_ai_port and live_workspace and len(settings.bluetooth_ai_secret) >= 32):
                raise ValueError("Bluetooth AI requires a loopback API port, live workspace, and 32+ character secret")
        Path(settings.db).parent.mkdir(parents=True, exist_ok=True)
        return settings

    def cloud_routes_for(self, workspace: str) -> bool:
        """Whether this workspace may use Android Local Server credentials from this server."""
        if self.cloud_workspaces is None:
            return True
        return workspace in self.cloud_workspaces

    @property
    def backups(self):
        return self.backup_dir or str(Path(self.db).resolve().parent / "backups")

    @property
    def android(self):
        return bool(self.live_workspace and self.sms_url and self.sms_user and self.sms_pass)
