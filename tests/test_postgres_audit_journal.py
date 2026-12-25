from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app.core.audit.postgres_journal import PostgresAuditJournal


@dataclass
class _AuditFakeCursor:
    rows: list[tuple[Any, ...]]
    queries: list[str] = field(default_factory=list)
    last_rows: list[tuple[Any, ...]] = field(default_factory=list)

    def __enter__(self) -> _AuditFakeCursor:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def execute(self, query: str, params: tuple[Any, ...] | None = None) -> None:
        q_norm = " ".join(query.split()).upper()
        self.queries.append(q_norm)
        self.last_rows = []
        p = params or ()

        if q_norm.startswith("INSERT INTO "):
            self.rows.append(p)
        elif q_norm.startswith(("SELECT HASH_ENTREE FROM ", "SELECT HASH_CHAINAGE FROM ")):
            org_id = str(p[0])
            matching = [r for r in self.rows if str(r[1]) == org_id]
            matching.sort(key=lambda r: (r[11], str(r[0])), reverse=True)
            self.last_rows = [(matching[0][10],)] if matching else []
        elif q_norm.startswith("SELECT ID, ORGANIZATION_ID"):
            org_id = str(p[0])
            matching = [r for r in self.rows if str(r[1]) == org_id]
            matching.sort(key=lambda r: (r[11], str(r[0])))
            self.last_rows = matching

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.last_rows[0] if self.last_rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self.last_rows)


@dataclass
class _AuditFakeConnection:
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)

    def cursor(self) -> _AuditFakeCursor:
        return _AuditFakeCursor(rows=self.rows, queries=self.queries)


def test_postgres_audit_journal_chainage_et_detection_alteration() -> None:
    conn = _AuditFakeConnection()
    journal = PostgresAuditJournal(conn=conn)

    org_id = uuid4()
    cabinet_id = uuid4()
    acteur_id = uuid4()
    t0 = datetime(2026, 12, 23, 20, 0, 0, tzinfo=timezone.utc)

    e1 = journal.enregistrer_et_chainer(
        organization_id=org_id,
        cabinet_id=cabinet_id,
        acteur_id=acteur_id,
        action="MANDAT_INVITE",
        cible_type="MandatCabinet",
        cible_id=str(uuid4()),
        avant_etat=None,
        apres_etat={"statut": "invite"},
        date_creation=t0,
    )
    e2 = journal.enregistrer_et_chainer(
        organization_id=org_id,
        cabinet_id=cabinet_id,
        acteur_id=acteur_id,
        action="MANDAT_ACTIVE",
        cible_type="MandatCabinet",
        cible_id=str(uuid4()),
        avant_etat={"statut": "invite"},
        apres_etat={"statut": "actif"},
        date_creation=t0 + timedelta(seconds=5),
    )

    assert e1["hash_precedent"] == "GENESIS"
    assert e2["hash_precedent"] == e1["hash_entree"]

    ok, err = journal.verifier_chaine_organisation(org_id)
    assert ok is True
    assert err is None

    assert not any(q.startswith("UPDATE ") or q.startswith("DELETE ") for q in conn.queries)

    # Simulation d'altération d'un état après coup en base
    row0 = list(conn.rows[0])
    row0[8] = '{"statut":"revoque"}'
    conn.rows[0] = tuple(row0)

    ok_after, err_after = journal.verifier_chaine_organisation(org_id)
    assert ok_after is False
    assert err_after is not None