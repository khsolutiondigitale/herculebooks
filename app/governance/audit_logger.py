from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from app.db.session import get_database_url, tenant_db_transaction


class AuditChainError(ValueError):
    """Levée lorsque le chaînage d'empreintes du journal d'audit est rompu."""


@dataclass(frozen=True)
class AuditEntry:
    """Entrée immuable du journal d'audit chaîné."""

    organization_id: str
    entity_type: str
    entity_id: str
    action: str
    actor_type: str
    actor_id: str
    rule_version: str | None
    payload_hash: str
    prev_entry_hash: str | None
    entry_hash: str
    created_at: datetime


def compute_payload_hash(payload: Mapping[str, Any]) -> str:
    """Calcule l'empreinte SHA-256 canonique d'un payload d'audit."""
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _compute_entry_hash(
    *,
    organization_id: str,
    entity_type: str,
    entity_id: str,
    action: str,
    actor_type: str,
    actor_id: str,
    rule_version: str | None,
    payload_hash: str,
    prev_entry_hash: str | None,
    created_at: datetime,
) -> str:
    material = "|".join(
        [
            organization_id,
            entity_type,
            entity_id,
            action,
            actor_type.upper(),
            actor_id,
            rule_version or "",
            payload_hash,
            prev_entry_hash or "",
            created_at.isoformat(),
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class AuditLogger:
    """Journal d'audit append-only avec chaînage SHA-256 par organisation."""

    def __init__(
        self,
        *,
        connection_factory: Callable[..., Any] | None = None,
        allow_memory_fallback: bool = True,
    ) -> None:
        self._connection_factory = connection_factory
        self._allow_memory_fallback = allow_memory_fallback
        self._memory_chain: dict[str, list[AuditEntry]] = {}

    def append(
        self,
        *,
        organization_id: str,
        entity_type: str,
        entity_id: str,
        action: str,
        actor_type: str,
        actor_id: str,
        payload: Mapping[str, Any],
        rule_version: str | None = None,
        created_at: datetime | None = None,
        prefer_memory_fallback: bool = False,
    ) -> AuditEntry:
        """Ajoute une entrée chaînée dans audit_journal (ou repli mémoire de test)."""
        actor_kind = actor_type.strip().upper()
        if actor_kind not in ("AI", "USER", "EXPERT", "SYSTEM"):
            raise ValueError(f"actor_type invalide : {actor_type}")

        timestamp = created_at or datetime.now(timezone.utc)
        payload_hash = compute_payload_hash(payload)

        dsn = get_database_url()
        if not prefer_memory_fallback and (dsn or self._connection_factory is not None):
            return self._append_postgres(
                organization_id=organization_id,
                entity_type=entity_type,
                entity_id=entity_id,
                action=action,
                actor_type=actor_kind,
                actor_id=actor_id,
                rule_version=rule_version,
                payload_hash=payload_hash,
                created_at=timestamp,
                dsn=dsn,
            )

        if not self._allow_memory_fallback and not prefer_memory_fallback:
            raise RuntimeError("DATABASE_URL non configurée et repli mémoire désactivé.")

        chain = self._memory_chain.setdefault(organization_id, [])
        prev_hash = chain[-1].entry_hash if chain else None
        entry_hash = _compute_entry_hash(
            organization_id=organization_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            actor_type=actor_kind,
            actor_id=actor_id,
            rule_version=rule_version,
            payload_hash=payload_hash,
            prev_entry_hash=prev_hash,
            created_at=timestamp,
        )
        entry = AuditEntry(
            organization_id=organization_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            actor_type=actor_kind,
            actor_id=actor_id,
            rule_version=rule_version,
            payload_hash=payload_hash,
            prev_entry_hash=prev_hash,
            entry_hash=entry_hash,
            created_at=timestamp,
        )
        chain.append(entry)
        return entry

    def verify_memory_chain(self, organization_id: str) -> bool:
        """Vérifie l'intégrité du chaînage en mémoire pour une organisation."""
        chain = self._memory_chain.get(organization_id, [])
        expected_prev: str | None = None
        for entry in chain:
            if entry.prev_entry_hash != expected_prev:
                raise AuditChainError(f"Lien cassé sur l'entité {entry.entity_id}.")
            recomputed = _compute_entry_hash(
                organization_id=entry.organization_id,
                entity_type=entry.entity_type,
                entity_id=entry.entity_id,
                action=entry.action,
                actor_type=entry.actor_type,
                actor_id=entry.actor_id,
                rule_version=entry.rule_version,
                payload_hash=entry.payload_hash,
                prev_entry_hash=entry.prev_entry_hash,
                created_at=entry.created_at,
            )
            if recomputed != entry.entry_hash:
                raise AuditChainError(f"Hash altéré sur l'entité {entry.entity_id}.")
            expected_prev = entry.entry_hash
        return True

    def _append_postgres(
        self,
        *,
        organization_id: str,
        entity_type: str,
        entity_id: str,
        action: str,
        actor_type: str,
        actor_id: str,
        rule_version: str | None,
        payload_hash: str,
        created_at: datetime,
        dsn: str | None,
    ) -> AuditEntry:
        tx_ctx = (
            self._connection_factory(organization_id=organization_id)
            if self._connection_factory is not None
            else tenant_db_transaction(organization_id, dsn=dsn)
        )

        with tx_ctx as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT entry_hash
                    FROM audit_journal
                    WHERE organization_id = %s
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (organization_id,),
                )
                row = cur.fetchone()
                prev_hash = str(row[0]) if row and row[0] else None

                entry_hash = _compute_entry_hash(
                    organization_id=organization_id,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    action=action,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    rule_version=rule_version,
                    payload_hash=payload_hash,
                    prev_entry_hash=prev_hash,
                    created_at=created_at,
                )

                cur.execute(
                    """
                    INSERT INTO audit_journal (
                        organization_id,
                        entity_type,
                        entity_id,
                        action,
                        actor_type,
                        actor_id,
                        rule_version,
                        payload_hash,
                        prev_entry_hash,
                        entry_hash,
                        created_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        organization_id,
                        entity_type,
                        entity_id,
                        action,
                        actor_type,
                        actor_id,
                        rule_version,
                        payload_hash,
                        prev_hash,
                        entry_hash,
                        created_at,
                    ),
                )

        return AuditEntry(
            organization_id=organization_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            actor_type=actor_type,
            actor_id=actor_id,
            rule_version=rule_version,
            payload_hash=payload_hash,
            prev_entry_hash=prev_hash,
            entry_hash=entry_hash,
            created_at=created_at,
        )
