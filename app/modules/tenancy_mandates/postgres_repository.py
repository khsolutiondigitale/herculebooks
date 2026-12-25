from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from .domain import (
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


class DbCursor(Protocol):
    def execute(self, query: str, params: tuple[Any, ...] | None = None) -> Any: ...
    def fetchone(self) -> tuple[Any, ...] | None: ...
    def fetchall(self) -> list[tuple[Any, ...]]: ...
    def __enter__(self) -> DbCursor: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...


class DbConnection(Protocol):
    def cursor(self) -> DbCursor: ...


@dataclass
class PostgresMandateRepository:
    """Implémentation PostgreSQL alignée sur sql/001_tenancy_and_audit.sql et sql/002_organisations_date_creation.sql."""

    conn: DbConnection

    def save_cabinet(self, cabinet: Cabinet) -> None:
        sql = """
        INSERT INTO cabinets (id, nom, siren, statut_compte, date_creation)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            nom = EXCLUDED.nom,
            siren = EXCLUDED.siren,
            statut_compte = EXCLUDED.statut_compte
        """
        with self.conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    str(cabinet.id),
                    cabinet.nom,
                    cabinet.siren,
                    cabinet.statut_compte.value,
                    cabinet.date_creation,
                ),
            )

    def get_cabinet(self, cabinet_id: UUID) -> Cabinet | None:
        sql = """
        SELECT id, nom, siren, statut_compte, date_creation
        FROM cabinets
        WHERE id = %s
        """
        with self.conn.cursor() as cur:
            cur.execute(sql, (str(cabinet_id),))
            row = cur.fetchone()
        if row is None:
            return None
        return Cabinet(
            id=UUID(str(row[0])),
            nom=row[1],
            siren=row[2],
            statut_compte=StatutCompteCabinet(row[3]),
            date_creation=_as_datetime(row[4]),
        )

    def save_organisation(self, organisation: Organisation) -> None:
        sql = """
        INSERT INTO organisations (
            id, siret, raison_sociale, statut_abonnement, statut_dossier, date_creation
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            siret = EXCLUDED.siret,
            raison_sociale = EXCLUDED.raison_sociale,
            statut_abonnement = EXCLUDED.statut_abonnement,
            statut_dossier = EXCLUDED.statut_dossier
        """
        with self.conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    str(organisation.id),
                    organisation.siret,
                    organisation.raison_sociale,
                    organisation.statut_abonnement.value,
                    organisation.statut_dossier.value,
                    organisation.date_creation,
                ),
            )

    def get_organisation(self, organization_id: UUID) -> Organisation | None:
        sql = """
        SELECT id, siret, raison_sociale, statut_abonnement, statut_dossier, date_creation
        FROM organisations
        WHERE id = %s
        """
        with self.conn.cursor() as cur:
            cur.execute(sql, (str(organization_id),))
            row = cur.fetchone()
        if row is None:
            return None
        return Organisation(
            id=UUID(str(row[0])),
            siret=row[1],
            raison_sociale=row[2],
            statut_abonnement=StatutAbonnement(row[3]),
            statut_dossier=StatutDossier(row[4]),
            date_creation=_as_datetime(row[5]),
        )

    def save_mandat(self, mandat: MandatCabinet) -> None:
        sql = """
        INSERT INTO mandats_cabinet (
            id, organization_id, cabinet_id, initiateur, niveau_acces,
            statut_mandat, date_creation, date_activation
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            initiateur = EXCLUDED.initiateur,
            niveau_acces = EXCLUDED.niveau_acces,
            statut_mandat = EXCLUDED.statut_mandat,
            date_activation = EXCLUDED.date_activation
        """
        with self.conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    str(mandat.id),
                    str(mandat.organization_id),
                    str(mandat.cabinet_id),
                    mandat.initiateur.value,
                    mandat.niveau_acces.value,
                    mandat.statut_mandat.value,
                    mandat.date_effet,
                    mandat.date_fin,
                ),
            )

    def get_mandat(self, mandat_id: UUID) -> MandatCabinet | None:
        sql = """
        SELECT
            id, organization_id, cabinet_id, initiateur, niveau_acces,
            statut_mandat, date_creation, date_activation
        FROM mandats_cabinet
        WHERE id = %s
        """
        with self.conn.cursor() as cur:
            cur.execute(sql, (str(mandat_id),))
            row = cur.fetchone()
        if row is None:
            return None
        return _row_to_mandat(row)

    def list_mandats_organisation(self, organization_id: UUID) -> list[MandatCabinet]:
        sql = """
        SELECT
            id, organization_id, cabinet_id, initiateur, niveau_acces,
            statut_mandat, date_creation, date_activation
        FROM mandats_cabinet
        WHERE organization_id = %s
        ORDER BY date_creation ASC
        """
        with self.conn.cursor() as cur:
            cur.execute(sql, (str(organization_id),))
            rows = cur.fetchall()
        return [_row_to_mandat(row) for row in rows]


def _as_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _row_to_mandat(row: tuple[Any, ...]) -> MandatCabinet:
    return MandatCabinet(
        id=UUID(str(row[0])),
        organization_id=UUID(str(row[1])),
        cabinet_id=UUID(str(row[2])),
        initiateur=InitiateurMandat(row[3]),
        niveau_acces=NiveauAccesMandat(row[4]),
        statut_mandat=StatutMandat(row[5]),
        date_effet=_as_datetime(row[6]),
        date_fin=_as_datetime(row[7]) if row[7] is not None else None,
    )