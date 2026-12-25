from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from uuid import UUID, uuid4

from .audit_adapter import MandateAuditRecorder
from .domain import DossierGelEcritureError
from .postgres_profil_tarifaire import PostgresProfilTarifaireStore
from .siret_pricing import StatutTarification

_CENT = Decimal("0.01")


def _arrondir(val: Decimal) -> Decimal:
    return val.quantize(_CENT, rounding=ROUND_HALF_UP)


class FacturationBloqueeError(DossierGelEcritureError):
    """Émission de facture impossible (incohérence fiscale, grâce expirée ou profil non verrouillé)."""


@dataclass(frozen=True)
class FactureAbonnement:
    id: UUID
    organization_id: UUID
    periode: str
    siret: str
    statut_tarif_source: str
    montant_ht: Decimal
    taux_tva: Decimal
    montant_tva: Decimal
    montant_ttc: Decimal
    statut_facture: str
    date_emission: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "organization_id": str(self.organization_id),
            "periode": self.periode,
            "siret": self.siret,
            "statut_tarif_source": self.statut_tarif_source,
            "montant_ht": str(self.montant_ht),
            "taux_tva": str(self.taux_tva),
            "montant_tva": str(self.montant_tva),
            "montant_ttc": str(self.montant_ttc),
            "statut_facture": self.statut_facture,
            "date_emission": self.date_emission.isoformat(),
        }


class MoteurFacturationAbonnement:
    def __init__(
        self,
        *,
        conn: Any,
        profil_store: PostgresProfilTarifaireStore,
        postgres_audit: MandateAuditRecorder | None = None,
        taux_tva_standard: Decimal = Decimal("0.20"),
    ) -> None:
        self.conn = conn
        self.profil_store = profil_store
        self.postgres_audit = postgres_audit
        self.taux_tva_standard = taux_tva_standard

    def emettre_facture_mensuelle(
        self,
        *,
        organization_id: UUID,
        acteur_id: UUID,
        periode: str,
        maintenant: datetime | None = None,
    ) -> FactureAbonnement:
        now = maintenant or datetime.now(timezone.utc)
        etat = self.profil_store.charger(organization_id)
        if etat is None:
            raise FacturationBloqueeError("Profil tarifaire introuvable pour cette organisation.")

        if etat.resultat.statut_tarif == StatutTarification.EN_ATTENTE_VALIDATION:
            raise FacturationBloqueeError(
                "Facturation bloquée : profil en attente de validation (incohérence TVA/CA)."
            )
        if etat.est_expire(now):
            raise FacturationBloqueeError(
                "Facturation bloquée : délai de grâce de 7 jours expiré."
            )

        existante = self.recuperer_facture(organization_id=organization_id, periode=periode)
        if existante is not None:
            return existante

        montant_ht = _arrondir(etat.resultat.tarif_mensuel_ht)
        taux_tva = self.taux_tva_standard if etat.resultat.tva_applicable else Decimal("0.0000")
        montant_tva = _arrondir(montant_ht * taux_tva)
        montant_ttc = _arrondir(montant_ht + montant_tva)

        facture = FactureAbonnement(
            id=uuid4(),
            organization_id=organization_id,
            periode=periode,
            siret=etat.resultat.siret,
            statut_tarif_source=etat.resultat.statut_tarif.value,
            montant_ht=montant_ht,
            taux_tva=taux_tva,
            montant_tva=montant_tva,
            montant_ttc=montant_ttc,
            statut_facture="EMISE",
            date_emission=now,
        )

        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO factures_abonnement (
                    id, organization_id, periode, siret, statut_tarif_source,
                    montant_ht, taux_tva, montant_tva, montant_ttc,
                    statut_facture, date_emission
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (organization_id, periode) DO NOTHING
                """,
                (
                    facture.id,
                    facture.organization_id,
                    facture.periode,
                    facture.siret,
                    facture.statut_tarif_source,
                    facture.montant_ht,
                    facture.taux_tva,
                    facture.montant_tva,
                    facture.montant_ttc,
                    facture.statut_facture,
                    facture.date_emission,
                ),
            )

        if self.postgres_audit is not None:
            self.postgres_audit.enregistrer_transition(
                organization_id=organization_id,
                cabinet_id=None,
                acteur_id=acteur_id,
                action="FACTURE_ABONNEMENT_EMISE",
                mandat_id=str(facture.id),
                avant_etat=None,
                apres_etat=facture.to_dict(),
            )

        return self.recuperer_facture(organization_id=organization_id, periode=periode) or facture

    def recuperer_facture(
        self,
        *,
        organization_id: UUID,
        periode: str,
    ) -> FactureAbonnement | None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id, organization_id, periode, siret, statut_tarif_source,
                    montant_ht, taux_tva, montant_tva, montant_ttc,
                    statut_facture, date_emission
                FROM factures_abonnement
                WHERE organization_id = %s AND periode = %s
                """,
                (organization_id, periode),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return FactureAbonnement(
            id=row[0],
            organization_id=row[1],
            periode=row[2],
            siret=row[3],
            statut_tarif_source=row[4],
            montant_ht=Decimal(str(row[5])),
            taux_tva=Decimal(str(row[6])),
            montant_tva=Decimal(str(row[7])),
            montant_ttc=Decimal(str(row[8])),
            statut_facture=row[9],
            date_emission=row[10],
        )