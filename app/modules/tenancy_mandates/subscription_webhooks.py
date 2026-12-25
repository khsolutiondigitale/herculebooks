from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from .audit_adapter import MandateAuditRecorder
from .domain import StatutAbonnement
from .service import TenancyMandateService


_EVENEMENT_VERS_STATUT: dict[str, StatutAbonnement] = {
    "invoice.paid": StatutAbonnement.ACTIF,
    "payment_intent.succeeded": StatutAbonnement.ACTIF,
    "invoice.payment_failed": StatutAbonnement.IMPAYE_SUSPENDU,
    "customer.subscription.deleted": StatutAbonnement.RESILIE,
}


@dataclass(frozen=True)
class ResultatWebhookPaiement:
    event_id: str
    organization_id: UUID
    type_evenement: str
    statut_abonnement: str
    statut_dossier: str
    deja_traite: bool


class GestionnaireWebhooksAbonnement:
    def __init__(
        self,
        *,
        conn: Any,
        service: TenancyMandateService,
        postgres_audit: MandateAuditRecorder | None = None,
    ) -> None:
        self.conn = conn
        self.service = service
        self.postgres_audit = postgres_audit

    def traiter_evenement(
        self,
        *,
        event_id: str,
        organization_id: UUID,
        type_evenement: str,
        acteur_id: UUID,
        reference_externe: str | None = None,
    ) -> ResultatWebhookPaiement:
        statut_cible = _EVENEMENT_VERS_STATUT.get(type_evenement)
        if statut_cible is None:
            raise ValueError(f"Type d'evenement webhook non supporte : {type_evenement}")

        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO webhooks_paiement (
                    event_id, organization_id, type_evenement, statut_cible,
                    reference_externe, date_traitement
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (event_id) DO NOTHING
                RETURNING event_id
                """,
                (
                    event_id,
                    organization_id,
                    type_evenement,
                    statut_cible.value,
                    reference_externe,
                    datetime.now(timezone.utc),
                ),
            )
            insere = cur.fetchone()

        org_courante = self.service.repository.get_organisation(organization_id)
        if org_courante is None:
            raise LookupError("Organisation introuvable.")

        if insere is None:
            return ResultatWebhookPaiement(
                event_id=event_id,
                organization_id=organization_id,
                type_evenement=type_evenement,
                statut_abonnement=org_courante.statut_abonnement.value,
                statut_dossier=org_courante.statut_dossier.value,
                deja_traite=True,
            )

        org_maj = self.service.changer_statut_abonnement(
            organization_id=organization_id,
            nouveau_statut=statut_cible,
            acteur_id=acteur_id,
        )

        if self.postgres_audit is not None:
            self.postgres_audit.enregistrer_transition(
                organization_id=organization_id,
                cabinet_id=None,
                acteur_id=acteur_id,
                action="WEBHOOK_PAIEMENT_TRAITE",
                mandat_id=str(organization_id),
                avant_etat={"statut_abonnement": org_courante.statut_abonnement.value},
                apres_etat={
                    "event_id": event_id,
                    "type_evenement": type_evenement,
                    "reference_externe": reference_externe,
                    "statut_abonnement": org_maj.statut_abonnement.value,
                    "statut_dossier": org_maj.statut_dossier.value,
                },
            )

        return ResultatWebhookPaiement(
            event_id=event_id,
            organization_id=organization_id,
            type_evenement=type_evenement,
            statut_abonnement=org_maj.statut_abonnement.value,
            statut_dossier=org_maj.statut_dossier.value,
            deja_traite=False,
        )