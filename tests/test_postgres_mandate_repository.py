from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.modules.tenancy_mandates.domain import (
    Cabinet,
    InitiateurMandat,
    MandatCabinet,
    NiveauAccesMandat,
    Organisation,
    StatutAbonnement,
    StatutCompteCabinet,
    StatutDossier,
    StatutMandat,
)
from app.modules.tenancy_mandates.postgres_repository import PostgresMandateRepository


@dataclass
class _FakeCursor:
    storage: dict[str, dict[tuple[Any, ...], tuple[Any, ...]]]
    last_rows: list[tuple[Any, ...]] = field(default_factory=list)

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def execute(self, query: str, params: tuple[Any, ...] | None = None) -> None:
        q = " ".join(query.split()).upper()
        p = params or ()
        self.last_rows = []

        if q.startswith("INSERT INTO CABINETS"):
            key = (str(p[0]),)
            existing = self.storage["cabinets"].get(key)
            date_creation = existing[4] if existing and "ON CONFLICT" in q else p[4]
            self.storage["cabinets"][key] = (p[0], p[1], p[2], p[3], date_creation)
        elif q.startswith("SELECT ") and "FROM CABINETS" in q:
            row = self.storage["cabinets"].get((str(p[0]),))
            self.last_rows = [row] if row else []
        elif q.startswith("INSERT INTO ORGANISATIONS"):
            key = (str(p[0]),)
            existing = self.storage["organisations"].get(key)
            date_creation = existing[5] if existing and "ON CONFLICT" in q else p[5]
            self.storage["organisations"][key] = (p[0], p[1], p[2], p[3], p[4], date_creation)
        elif q.startswith("SELECT ") and "FROM ORGANISATIONS" in q:
            row = self.storage["organisations"].get((str(p[0]),))
            self.last_rows = [row] if row else []
        elif q.startswith("INSERT INTO MANDATS_CABINET"):
            key = (str(p[0]),)
            existing = self.storage["mandats"].get(key)
            date_creation = existing[6] if existing and "ON CONFLICT" in q else p[6]
            self.storage["mandats"][key] = (
                p[0],
                p[1],
                p[2],
                p[3],
                p[4],
                p[5],
                date_creation,
                p[7],
            )
        elif q.startswith("SELECT ") and "FROM MANDATS_CABINET" in q and "WHERE ID = %S" in q:
            row = self.storage["mandats"].get((str(p[0]),))
            self.last_rows = [row] if row else []
        elif (
            q.startswith("SELECT ")
            and "FROM MANDATS_CABINET" in q
            and "WHERE ORGANIZATION_ID = %S" in q
        ):
            org_id = str(p[0])
            rows = [
                row for row in self.storage["mandats"].values() if str(row[1]) == org_id
            ]
            rows.sort(key=lambda r: r[6])
            self.last_rows = rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.last_rows[0] if self.last_rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self.last_rows)


@dataclass
class _FakeConnection:
    storage: dict[str, dict[tuple[Any, ...], tuple[Any, ...]]] = field(
        default_factory=lambda: {"cabinets": {}, "organisations": {}, "mandats": {}}
    )

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(storage=self.storage)


def test_postgres_repository_roundtrip_et_filtre() -> None:
    repo = PostgresMandateRepository(conn=_FakeConnection())
    maintenant = datetime.now(timezone.utc)

    cabinet = Cabinet(
        id=uuid4(),
        nom="Cabinet PG",
        siren="111222333",
        statut_compte=StatutCompteCabinet.ACTIF,
        date_creation=maintenant,
    )
    org_a = Organisation(
        id=uuid4(),
        siret="11122233300011",
        raison_sociale="Client PG A",
        statut_abonnement=StatutAbonnement.ACTIF,
        statut_dossier=StatutDossier.ACTIF,
        date_creation=maintenant,
    )
    org_b = Organisation(
        id=uuid4(),
        siret="44455566600022",
        raison_sociale="Client PG B",
        statut_abonnement=StatutAbonnement.ACTIF,
        statut_dossier=StatutDossier.ACTIF,
        date_creation=maintenant,
    )
    mandat_a = MandatCabinet(
        id=uuid4(),
        organization_id=org_a.id,
        cabinet_id=cabinet.id,
        initiateur=InitiateurMandat.CLIENT,
        statut_mandat=StatutMandat.ACTIF,
        niveau_acces=NiveauAccesMandat.LECTURE_ECRITURE,
        date_effet=maintenant,
        date_fin=None,
    )
    mandat_b = MandatCabinet(
        id=uuid4(),
        organization_id=org_b.id,
        cabinet_id=cabinet.id,
        initiateur=InitiateurMandat.CLIENT,
        statut_mandat=StatutMandat.ACTIF,
        niveau_acces=NiveauAccesMandat.LECTURE_ECRITURE,
        date_effet=maintenant,
        date_fin=None,
    )

    repo.save_cabinet(cabinet)
    repo.save_organisation(org_a)
    repo.save_organisation(org_b)
    repo.save_mandat(mandat_a)
    repo.save_mandat(mandat_b)

    assert repo.get_cabinet(cabinet.id) == cabinet
    assert repo.get_organisation(org_a.id) == org_a
    assert repo.get_mandat(mandat_a.id) == mandat_a

    mandats_a = repo.list_mandats_organisation(org_a.id)
    assert [m.id for m in mandats_a] == [mandat_a.id]