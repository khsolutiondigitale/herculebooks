from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from app.modules.tenancy_mandates.postgres_repository import DbConnection

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
GENESIS_HASH = "GENESIS"


def _valider_identifiant_sql(nom: str, libelle: str) -> str:
    if not _IDENT_RE.match(nom):
        raise ValueError(f"Nom {libelle} invalide : {nom!r}")
    return nom


def _canonical_json(payload: dict[str, Any] | None) -> str:
    if payload is None:
        return "null"
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _normaliser_date_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def calculer_hash_entree(
    *,
    entree_id: str,
    organization_id: str,
    cabinet_id: str | None,
    acteur_id: str,
    action: str,
    cible_type: str,
    cible_id: str,
    avant_etat: dict[str, Any] | None,
    apres_etat: dict[str, Any] | None,
    hash_precedent: str,
    date_creation: datetime,
) -> str:
    charge = "|".join(
        [
            str(entree_id),
            str(organization_id),
            str(cabinet_id) if cabinet_id is not None else "",
            str(acteur_id),
            str(action),
            str(cible_type),
            str(cible_id),
            _canonical_json(avant_etat),
            _canonical_json(apres_etat),
            str(hash_precedent),
            _normaliser_date_iso(date_creation),
        ]
    )
    return hashlib.sha256(charge.encode("utf-8")).hexdigest()


@dataclass
class PostgresAuditJournal:
    """Journal d'audit PostgreSQL en append-only (INSERT uniquement)."""

    conn: DbConnection
    table_name: str = "journal_audit"
    colonne_hash: str = "hash_chainage"
    colonne_date: str = "horodatage_utc"

    def __post_init__(self) -> None:
        self.table_name = _valider_identifiant_sql(self.table_name, "de table d'audit")
        self.colonne_hash = _valider_identifiant_sql(self.colonne_hash, "de colonne hash")
        self.colonne_date = _valider_identifiant_sql(self.colonne_date, "de colonne date")

    def inserer_entree(
        self,
        *,
        entree_id: UUID,
        organization_id: UUID,
        cabinet_id: UUID | None,
        acteur_id: UUID,
        action: str,
        cible_type: str,
        cible_id: str,
        avant_etat: dict[str, Any] | None,
        apres_etat: dict[str, Any] | None,
        hash_precedent: str,
        hash_entree: str,
        date_creation: datetime,
    ) -> None:
        sql = f"""
        INSERT INTO {self.table_name} (
            id,
            organization_id,
            cabinet_id,
            acteur_id,
            action,
            cible_type,
            cible_id,
            avant_etat,
            apres_etat,
            hash_precedent,
            {self.colonne_hash},
            {self.colonne_date}
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
        """
        params = (
            str(entree_id),
            str(organization_id),
            str(cabinet_id) if cabinet_id is not None else None,
            str(acteur_id),
            action,
            cible_type,
            str(cible_id),
            json.dumps(avant_etat, sort_keys=True) if avant_etat is not None else None,
            json.dumps(apres_etat, sort_keys=True) if apres_etat is not None else None,
            hash_precedent,
            hash_entree,
            date_creation,
        )
        with self.conn.cursor() as cur:
            cur.execute(sql, params)

    def dernier_hash_organisation(self, organization_id: UUID) -> str:
        sql = f"""
        SELECT {self.colonne_hash}
        FROM {self.table_name}
        WHERE organization_id = %s
        ORDER BY {self.colonne_date} DESC, id DESC
        LIMIT 1
        """
        with self.conn.cursor() as cur:
            cur.execute(sql, (str(organization_id),))
            row = cur.fetchone()
        if row is None or not row[0]:
            return GENESIS_HASH
        return str(row[0])

    def enregistrer_et_chainer(
        self,
        *,
        organization_id: UUID,
        cabinet_id: UUID | None,
        acteur_id: UUID,
        action: str,
        cible_type: str,
        cible_id: str,
        avant_etat: dict[str, Any] | None,
        apres_etat: dict[str, Any] | None,
        date_creation: datetime | None = None,
        entree_id: UUID | None = None,
    ) -> dict[str, Any]:
        eid = entree_id or uuid4()
        ts = date_creation or datetime.now(timezone.utc)
        hash_precedent = self.dernier_hash_organisation(organization_id)
        hash_entree = calculer_hash_entree(
            entree_id=str(eid),
            organization_id=str(organization_id),
            cabinet_id=str(cabinet_id) if cabinet_id is not None else None,
            acteur_id=str(acteur_id),
            action=action,
            cible_type=cible_type,
            cible_id=str(cible_id),
            avant_etat=avant_etat,
            apres_etat=apres_etat,
            hash_precedent=hash_precedent,
            date_creation=ts,
        )
        self.inserer_entree(
            entree_id=eid,
            organization_id=organization_id,
            cabinet_id=cabinet_id,
            acteur_id=acteur_id,
            action=action,
            cible_type=cible_type,
            cible_id=str(cible_id),
            avant_etat=avant_etat,
            apres_etat=apres_etat,
            hash_precedent=hash_precedent,
            hash_entree=hash_entree,
            date_creation=ts,
        )
        return {
            "id": str(eid),
            "hash_precedent": hash_precedent,
            "hash_entree": hash_entree,
            "date_creation": ts,
        }

    def lister_entrees_organisation(self, organization_id: UUID) -> list[dict[str, Any]]:
        sql = f"""
        SELECT
            id,
            organization_id,
            cabinet_id,
            acteur_id,
            action,
            cible_type,
            cible_id,
            avant_etat,
            apres_etat,
            hash_precedent,
            {self.colonne_hash},
            {self.colonne_date}
        FROM {self.table_name}
        WHERE organization_id = %s
        ORDER BY {self.colonne_date} ASC, id ASC
        """
        with self.conn.cursor() as cur:
            cur.execute(sql, (str(organization_id),))
            rows = cur.fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "id": str(row[0]),
                    "organization_id": str(row[1]),
                    "cabinet_id": str(row[2]) if row[2] is not None else None,
                    "acteur_id": str(row[3]),
                    "action": str(row[4]),
                    "cible_type": str(row[5]),
                    "cible_id": str(row[6]),
                    "avant_etat": _parse_json(row[7]),
                    "apres_etat": _parse_json(row[8]),
                    "hash_precedent": str(row[9]),
                    "hash_entree": str(row[10]),
                    "date_creation": _parse_datetime(row[11]),
                }
            )
        return result

    def verifier_chaine_organisation(self, organization_id: UUID) -> tuple[bool, str | None]:
        entrees = self.lister_entrees_organisation(organization_id)
        hash_attendu_precedent = GENESIS_HASH

        for entree in entrees:
            if str(entree["hash_precedent"]) != hash_attendu_precedent:
                return False, f"Cassure de chaine sur l'entree {entree['id']}"

            hash_calcule = calculer_hash_entree(
                entree_id=str(entree["id"]),
                organization_id=str(entree["organization_id"]),
                cabinet_id=str(entree["cabinet_id"]) if entree["cabinet_id"] is not None else None,
                acteur_id=str(entree["acteur_id"]),
                action=str(entree["action"]),
                cible_type=str(entree["cible_type"]),
                cible_id=str(entree["cible_id"]),
                avant_etat=entree["avant_etat"],
                apres_etat=entree["apres_etat"],
                hash_precedent=str(entree["hash_precedent"]),
                date_creation=entree["date_creation"],
            )
            if hash_calcule != str(entree["hash_entree"]):
                return False, f"Alteration detectee sur l'entree {entree['id']}"

            hash_attendu_precedent = str(entree["hash_entree"])

        return True, None


def _parse_json(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    return json.loads(str(value))


def _parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))