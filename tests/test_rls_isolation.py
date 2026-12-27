from __future__ import annotations

import os
from uuid import uuid4

import psycopg
import pytest


@pytest.mark.skipif(
    not (os.getenv("RLS_TEST_DATABASE_URL") or os.getenv("DATABASE_URL")),
    reason="RLS_TEST_DATABASE_URL ou DATABASE_URL non defini pour le test d'isolation RLS",
)
def test_isolation_multi_tenant_rls_organisations() -> None:
    rls_url = os.getenv("RLS_TEST_DATABASE_URL")
    admin_url = os.getenv("DATABASE_URL")
    target_url = rls_url or admin_url
    assert target_url is not None

    org_a = uuid4()
    org_b = uuid4()
    siret_a = f"9{str(uuid4().int)[:13]}"
    siret_b = f"8{str(uuid4().int)[:13]}"

    if rls_url and admin_url:
        seed_conn = psycopg.connect(admin_url, autocommit=False)
        try:
            with seed_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO organisations (id, siret, raison_sociale, statut_abonnement, statut_dossier)
                    VALUES (%s, %s, %s, 'ACTIF', 'ACTIF'), (%s, %s, %s, 'ACTIF', 'ACTIF')
                    """,
                    (str(org_a), siret_a, "Org A RLS", str(org_b), siret_b, "Org B RLS"),
                )
            seed_conn.commit()
        finally:
            seed_conn.close()

        conn = psycopg.connect(rls_url, autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM organisations WHERE id IN (%s, %s)", (str(org_a), str(org_b)))
                assert cur.fetchone()[0] == 0, "Fuite sans app.current_org_id en mode RLS strict."

                cur.execute("SELECT set_config('app.current_org_id', %s, true)", (str(org_a),))
                cur.execute("SELECT id::text FROM organisations WHERE id IN (%s, %s)", (str(org_a), str(org_b)))
                visible_ids = {str(r[0]) for r in cur.fetchall()}
                assert visible_ids == {str(org_a)}, f"Fuite multi-tenant RLS detectee: {visible_ids}"
            conn.rollback()
        finally:
            conn.close()
            cleanup_conn = psycopg.connect(admin_url, autocommit=False)
            try:
                with cleanup_conn.cursor() as cur:
                    cur.execute("DELETE FROM organisations WHERE id IN (%s, %s)", (str(org_a), str(org_b)))
                cleanup_conn.commit()
            finally:
                cleanup_conn.close()
        return

    conn = psycopg.connect(target_url, autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    current_user,
                    COALESCE(r.rolbypassrls OR r.rolsuper, false)
                FROM pg_catalog.pg_roles r
                WHERE r.rolname = current_user
                """
            )
            role_row = cur.fetchone()
            current_user = role_row[0] if role_row else "unknown"
            bypass_rls = bool(role_row[1]) if role_row else False

            cur.execute(
                """
                SELECT relrowsecurity, relforcerowsecurity
                FROM pg_catalog.pg_class
                WHERE relname = 'organisations'
                """
            )
            rls_row = cur.fetchone()
            assert rls_row is not None, "Table organisations introuvable."
            rls_enabled, rls_forced = bool(rls_row[0]), bool(rls_row[1])
            if not rls_enabled:
                pytest.skip("RLS non activee sur organisations (rowsecurity=False).")

            cur.execute(
                """
                INSERT INTO organisations (id, siret, raison_sociale, statut_abonnement, statut_dossier)
                VALUES (%s, %s, %s, 'ACTIF', 'ACTIF'), (%s, %s, %s, 'ACTIF', 'ACTIF')
                """,
                (str(org_a), siret_a, "Org A RLS", str(org_b), siret_b, "Org B RLS"),
            )

            cur.execute("SELECT set_config('app.current_org_id', %s, true)", (str(org_a),))
            cur.execute(
                "SELECT id FROM organisations WHERE id IN (%s, %s)",
                (str(org_a), str(org_b)),
            )
            visible_ids = {str(r[0]) for r in cur.fetchall()}

            if not bypass_rls and rls_forced:
                assert visible_ids == {str(org_a)}, (
                    f"Fuite multi-tenant RLS detectee: {visible_ids} (user={current_user})"
                )
            else:
                assert {str(org_a), str(org_b)}.issubset(visible_ids)
                pytest.skip(
                    f"Connexion role '{current_user}' (bypass_rls={bypass_rls}, force_rls={rls_forced}) : "
                    "definir RLS_TEST_DATABASE_URL pour valider l'application stricte du RLS."
                )
        conn.rollback()
    finally:
        conn.close()
