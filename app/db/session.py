from __future__ import annotations

import os
import re
from contextlib import contextmanager
from typing import Any, Iterator
from uuid import UUID

_UUID_PATTERN = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class DatabaseConfigError(RuntimeError):
    """Levée lorsque la configuration PostgreSQL est absente ou invalide."""


class TenantContextError(ValueError):
    """Levée lorsque l'identifiant d'organisation (RLS) est absent ou invalide."""


def get_database_url() -> str | None:
    """Récupère l'URL PostgreSQL depuis l'environnement."""
    for env_key in ("DATABASE_URL", "HERCULE_DATABASE_URL", "POSTGRES_DSN"):
        value = os.getenv(env_key, "").strip()
        if value:
            return value
    return None


def is_database_configured() -> bool:
    """Indique si une connexion PostgreSQL est configurée."""
    return get_database_url() is not None


def _normalize_tenant_id(organization_id: str | UUID) -> str:
    """Valide et normalise l'UUID du locataire pour éviter toute injection."""
    raw = str(organization_id).strip()
    if not _UUID_PATTERN.match(raw):
        raise TenantContextError("organization_id doit être un UUID valide.")
    return str(UUID(raw))


def _connect_postgres(dsn: str) -> Any:
    """Ouvre une connexion PostgreSQL via psycopg (v3) ou psycopg2."""
    try:
        import psycopg  # type: ignore

        return psycopg.connect(dsn)
    except ImportError:
        pass

    try:
        import psycopg2  # type: ignore

        return psycopg2.connect(dsn)
    except ImportError as exc:
        raise DatabaseConfigError(
            "Aucun pilote PostgreSQL disponible (psycopg ou psycopg2 requis)."
        ) from exc


def _apply_tenant_rls(conn: Any, tenant_uuid: str) -> None:
    """Injecte app.current_tenant_id dans la transaction courante (SET LOCAL)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT set_config('app.current_tenant_id', %s, true);",
            (tenant_uuid,),
        )


@contextmanager
def tenant_db_transaction(
    organization_id: str | UUID,
    *,
    dsn: str | None = None,
    autocommit_fallback: bool = False,
) -> Iterator[Any]:
    """
    Ouvre une transaction PostgreSQL cloisonnée par organization_id (RLS).

    - Valide l'UUID du locataire.
    - Applique set_config('app.current_tenant_id', tenant_uuid, true) en LOCAL.
    - Commit si tout réussit, rollback sinon.
    """
    tenant_uuid = _normalize_tenant_id(organization_id)
    resolved_dsn = (dsn or get_database_url() or "").strip()
    if not resolved_dsn:
        if autocommit_fallback:
            yield None
            return
        raise DatabaseConfigError(
            "DATABASE_URL n'est pas configurée pour ouvrir une transaction PostgreSQL."
        )

    conn = _connect_postgres(resolved_dsn)
    try:
        _apply_tenant_rls(conn, tenant_uuid)
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        finally:
            conn.close()
        raise
    else:
        conn.close()
