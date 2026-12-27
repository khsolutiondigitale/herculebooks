from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from uuid import uuid4

import psycopg
import pytest


@pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="DATABASE_URL non defini pour le test append-only journal_audit",
)
def test_journal_audit_bloque_update_et_delete() -> None:
    database_url = os.environ["DATABASE_URL"]
    org_id = uuid4()
    actor_id = uuid4()
    entry_id = uuid4()
    action = "APPEND_ONLY_CHECK"
    horodatage_utc = datetime.now(timezone.utc)
    apres_etat = {"source": "pytest_append_only"}
    hash_precedent = "GENESIS"
    payload_hash = json.dumps(
        {
            "id": str(entry_id),
            "organization_id": str(org_id),
            "acteur_id": str(actor_id),
            "action": action,
            "cible_type": "ENGINE",
            "cible_id": str(org_id),
            "avant_etat": None,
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
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO journal_audit (
                    id, organization_id, cabinet_id, acteur_id, action,
                    cible_type, cible_id, avant_etat, apres_etat,
                    horodatage_utc, hash_precedent, hash_chainage
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, NULL, %s::jsonb, %s, %s, %s)
                """,
                (
                    str(entry_id),
                    str(org_id),
                    None,
                    str(actor_id),
                    action,
                    "ENGINE",
                    str(org_id),
                    json.dumps(apres_etat),
                    horodatage_utc,
                    hash_precedent,
                    hash_chainage,
                ),
            )

        update_blocked = False
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE journal_audit SET action = %s WHERE id = %s",
                    ("MUTATED", str(entry_id)),
                )
        except psycopg.Error:
            update_blocked = True

        delete_blocked = False
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM journal_audit WHERE id = %s", (str(entry_id),))
        except psycopg.Error:
            delete_blocked = True

        assert update_blocked, "UPDATE sur journal_audit n'est pas bloque en base (trigger/ACL manquant)."
        assert delete_blocked, "DELETE sur journal_audit n'est pas bloque en base (trigger/ACL manquant)."
    finally:
        conn.close()
