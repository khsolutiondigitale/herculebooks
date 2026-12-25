from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class AppConfig:
    env: str
    database_url: str | None
    audit_file_path: str | None


def load_config() -> AppConfig:
    return AppConfig(
        env=os.getenv("APP_ENV", "dev"),
        database_url=os.getenv("DATABASE_URL"),
        audit_file_path=os.getenv("AUDIT_FILE_PATH"),
    )