import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    db_dsn: str
    admin_username: str
    admin_password: str
    secure_cookie: bool = False
    legacy_path: Path | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            legacy_path=Path(path) if (path := os.getenv("MINIWIKI_LEGACY_SQLITE")) else None,
            db_dsn=os.getenv("MINIWIKI_DATABASE_URL", ""),
            admin_username=os.getenv("MINIWIKI_ADMIN_USERNAME", "admin"),
            admin_password=os.getenv("MINIWIKI_ADMIN_PASSWORD", ""),
            secure_cookie=os.getenv("MINIWIKI_SECURE_COOKIE", "false").lower() == "true",
        )
