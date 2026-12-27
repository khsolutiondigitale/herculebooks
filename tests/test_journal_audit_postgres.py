from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from uuid import uuid4

import psycopg
import pytest

from app.core.audit.postgres_journal import PostgresAuditJournal
from app.governance import AuditLogger
from app.security import EnvironmentMode


@pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="DATABASE_URL non defini pour le test d'integration journal_audit",
)
def test_ecriture_et_lecture_reelle_journal_audit_prod() -> None:
    database_url = os.environ["DATABASE_URL"]
    org_id = uuid4()
    actor_id = uuid4()
    entry_id = uuid4()
    action = "PROD_AUDIT_SMOKE_TEST"
    horodatage_utc = datetime.now(timezone.utc)
    avant_etat = None
    apres_etat = {"source": "pytest_prod_smoke"}
    hash_precedent = "GENESIS"
    payload_hash = json.dumps(
        {
            "id": str(entry_id),
            "organization_id": str(org_id),
            "acteur_id": str(actor_id),
            "action": action,
            "cible_type": "ENGINE",
            "cible_id": str(org_id),
            "avant_etat": avant_etat,
            "apres_etat": apres_etat,
            "horodatage_utc": horodatage_utc.isoformat(),
            "hash_precedent": hash_precedent,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    hash_chainage = hashlib.sha256(payload_hash).hexdigest()

    conn = psycopg.connect(database_url, autocommit=True)
    try:
        journal = PostgresAuditJournal(conn=conn, table_name="journal_audit")
        logger = AuditLogger(
            connection_factory=lambda: psycopg.connect(database_url, autocommit=True),
            allow_memory_fallback=False,
        )
        assert getattr(logger, "_allow_memory_fallback", False) is False
        assert EnvironmentMode.PROD.value == "prod"

        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO journal_audit (
                    id,
                    organization_id,
                    cabinet_id,
                    acteur_id,
                    action,
                    cible_type,
                    cible_id,
                    avant_etat,
                    apres_etat,
                    horodatage_utc,
                    hash_precedent,
                    hash_chainage
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
                """,
                (
                    str(entry_id),
                    str(org_id),
                    None,
                    str(actor_id),
                    action,
                    "ENGINE",
                    str(org_id),
                    json.dumps(avant_etat) if avant_etat is not None else None,
                    json.dumps(apres_etat),
                    horodatage_utc,
                    hash_precedent,
                    hash_chainage,
                ),
            )
            cur.execute(
                """
                SELECT id, organization_id, action, hash_chainage
                FROM journal_audit
                WHERE id = %s
                """,
                (str(entry_id),),
            )
            row = cur.fetchone()

        assert row is not None
        assert str(row[0]) == str(entry_id)
        assert str(row[1]) == str(org_id)
        assert row[2] == action
        assert row[3] == hash_chainage
        assert journal.table_name == "journal_audit"

        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM journal_audit WHERE id = %s", (str(entry_id),))
        except psycopg.Error:
            pass
    finally:
        conn.close()
