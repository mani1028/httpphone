"""Optional encryption at rest for secrets and message text stored in SQLite.

With `HTTPPHONE_DATA_KEY` set, values are sealed with Fernet (AES-128-CBC + HMAC-SHA256) and stored with an
`enc:v1:` prefix. Plain values stay readable, so a key can be added to an existing database and rows are
sealed as they are rewritten or by `Store.seal_existing`. Losing the key makes sealed values unreadable.
"""

from cryptography.fernet import Fernet, InvalidToken

PREFIX = "enc:v1:"


class Vault:
    def __init__(self, key: str = ""):
        self.fernet = None
        if key:
            try:
                self.fernet = Fernet(key.encode())
            except ValueError as error:
                raise ValueError("HTTPPHONE_DATA_KEY must be a Fernet key (32 url-safe base64 bytes)") from error

    @property
    def enabled(self) -> bool:
        return self.fernet is not None

    def seal(self, value: str) -> str:
        if not self.fernet or not value:
            return value
        return PREFIX + self.fernet.encrypt(value.encode()).decode()

    def open(self, value: str) -> str:
        if not value or not value.startswith(PREFIX):
            return value
        if not self.fernet:
            raise RuntimeError("Stored data is encrypted but HTTPPHONE_DATA_KEY is not set")
        try:
            return self.fernet.decrypt(value[len(PREFIX):].encode()).decode()
        except InvalidToken as error:
            raise RuntimeError("HTTPPHONE_DATA_KEY cannot decrypt stored data") from error

    def open_or_empty(self, value: str) -> str:
        """Like open, but returns '' when the key cannot decrypt (keeps activity/history readable)."""
        try:
            return self.open(value)
        except RuntimeError:
            return ""
