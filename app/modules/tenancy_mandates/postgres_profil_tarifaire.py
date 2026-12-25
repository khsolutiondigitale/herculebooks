from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from typing import Any
from uuid import UUID

from .siret_pricing import (
    ProfilSiretInput,
    RegimeTva,
    ResultatTarificationSiret,
    StatutTarification,
)


@dataclass(frozen=True)
class EtatProfilTarifairePersiste:
    organization_id: UUID
    profil: ProfilSiretInput
    resultat: ResultatTarificationSiret
    date_creation: datetime
    date_mise_a_jour: datetime
    date_expiration_grace: datetime | None

    def est_expire(self, maintenant: datetime | None = None) -> bool:
        if self.resultat.statut_tarif != StatutTarification.COMPLEMENT_REQUIS:
            return False
        if self.date_expiration_grace is None:
            return False
        ref = maintenant or datetime.now(timezone.utc)
        return ref >= self.date_expiration_grace


class PostgresProfilTarifaireStore:
    def __init__(self, *, conn: Any, delai_grace_jours: int = 7) -> None:
        self.conn = conn
        self.delai_grace_jours = delai_grace_jours

    def sauvegarder(
        self,
        *,
        organization_id: UUID,
        profil: ProfilSiretInput,
        resultat: ResultatTarificationSiret,
        maintenant: datetime | None = None,
    ) -> EtatProfilTarifairePersiste:
        now = maintenant or datetime.now(timezone.utc)
        existant = self.charger(organization_id)

        date_creation = existant.date_creation if existant is not None else now
        if resultat.statut_tarif == StatutTarification.COMPLEMENT_REQUIS:
            date_expiration_grace = (
                existant.date_expiration_grace
                if existant is not None and existant.date_expiration_grace is not None
                else now + timedelta(days=self.delai_grace_jours)
            )
        else:
            date_expiration_grace = None

        regime_val = profil.regime_tva.value if profil.regime_tva is not None else None
        champs_json = json.dumps(list(resultat.champs_manquants))
        alertes_json = json.dumps(list(resultat.alertes_coherence))

        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO profils_tarifaires (
                    organization_id,
                    siret,
                    siren,
                    ca_annuel_ht,
                    nb_salaries,
                    regime_tva,
                    forme_juridique,
                    est_entite_liee_groupe,
                    source_donnees,
                    palier_libelle,
                    statut_tarif,
                    tarif_mensuel_ht,
                    tarif_annuel_ht,
                    tva_applicable,
                    champs_manquants,
                    alertes_coherence,
                    date_creation,
                    date_mise_a_jour,
                    date_expiration_grace
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s
                )
                ON CONFLICT (organization_id) DO UPDATE SET
                    siret = EXCLUDED.siret,
                    siren = EXCLUDED.siren,
                    ca_annuel_ht = EXCLUDED.ca_annuel_ht,
                    nb_salaries = EXCLUDED.nb_salaries,
                    regime_tva = EXCLUDED.regime_tva,
                    forme_juridique = EXCLUDED.forme_juridique,
                    est_entite_liee_groupe = EXCLUDED.est_entite_liee_groupe,
                    source_donnees = EXCLUDED.source_donnees,
                    palier_libelle = EXCLUDED.palier_libelle,
                    statut_tarif = EXCLUDED.statut_tarif,
                    tarif_mensuel_ht = EXCLUDED.tarif_mensuel_ht,
                    tarif_annuel_ht = EXCLUDED.tarif_annuel_ht,
                    tva_applicable = EXCLUDED.tva_applicable,
                    champs_manquants = EXCLUDED.champs_manquants,
                    alertes_coherence = EXCLUDED.alertes_coherence,
                    date_mise_a_jour = EXCLUDED.date_mise_a_jour,
                    date_expiration_grace = EXCLUDED.date_expiration_grace
                """,
                (
                    organization_id,
                    resultat.siret,
                    resultat.siren,
                    profil.ca_annuel_ht,
                    profil.nb_salaries,
                    regime_val,
                    profil.forme_juridique,
                    profil.est_entite_liee_groupe,
                    profil.source_donnees,
                    resultat.palier_libelle,
                    resultat.statut_tarif.value,
                    resultat.tarif_mensuel_ht,
                    resultat.tarif_annuel_ht,
                    resultat.tva_applicable,
                    champs_json,
                    alertes_json,
                    date_creation,
                    now,
                    date_expiration_grace,
                ),
            )

        return EtatProfilTarifairePersiste(
            organization_id=organization_id,
            profil=profil,
            resultat=resultat,
            date_creation=date_creation,
            date_mise_a_jour=now,
            date_expiration_grace=date_expiration_grace,
        )

    def charger(self, organization_id: UUID) -> EtatProfilTarifairePersiste | None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    organization_id,
                    siret,
                    siren,
                    ca_annuel_ht,
                    nb_salaries,
                    regime_tva,
                    forme_juridique,
                    est_entite_liee_groupe,
                    source_donnees,
                    palier_libelle,
                    statut_tarif,
                    tarif_mensuel_ht,
                    tarif_annuel_ht,
                    tva_applicable,
                    champs_manquants,
                    alertes_coherence,
                    date_creation,
                    date_mise_a_jour,
                    date_expiration_grace
                FROM profils_tarifaires
                WHERE organization_id = %s
                """,
                (organization_id,),
            )
            row = cur.fetchone()

        if row is None:
            return None

        (
            org_id,
            siret,
            siren,
            ca_annuel_ht,
            nb_salaries,
            regime_tva_raw,
            forme_juridique,
            est_entite_liee_groupe,
            source_donnees,
            palier_libelle,
            statut_tarif_raw,
            tarif_mensuel_ht,
            tarif_annuel_ht,
            tva_applicable,
            champs_raw,
            alertes_raw,
            date_creation,
            date_mise_a_jour,
            date_expiration_grace,
        ) = row

        champs = tuple(champs_raw if isinstance(champs_raw, list) else json.loads(champs_raw or "[]"))
        alertes = tuple(
            alertes_raw if isinstance(alertes_raw, list) else json.loads(alertes_raw or "[]")
        )
        regime_tva = RegimeTva(regime_tva_raw) if regime_tva_raw else None
        statut_tarif = StatutTarification(statut_tarif_raw)

        profil = ProfilSiretInput(
            siret=siret,
            ca_annuel_ht=Decimal(str(ca_annuel_ht)) if ca_annuel_ht is not None else None,
            nb_salaries=nb_salaries,
            regime_tva=regime_tva,
            forme_juridique=forme_juridique,
            est_entite_liee_groupe=bool(est_entite_liee_groupe),
            source_donnees=source_donnees,
        )

        payload = {
            "siret": siret,
            "siren": siren,
            "palier": palier_libelle,
            "statut_tarif": statut_tarif.value,
            "tarif_mensuel_ht": str(Decimal(str(tarif_mensuel_ht))),
            "tarif_annuel_ht": str(Decimal(str(tarif_annuel_ht))),
            "tva_applicable": bool(tva_applicable),
            "champs_manquants": list(champs),
            "alertes_coherence": list(alertes),
            "source_donnees": source_donnees,
        }

        resultat = ResultatTarificationSiret(
            siret=siret,
            siren=siren,
            palier_libelle=palier_libelle,
            statut_tarif=statut_tarif,
            tarif_mensuel_ht=Decimal(str(tarif_mensuel_ht)),
            tarif_annuel_ht=Decimal(str(tarif_annuel_ht)),
            tva_applicable=bool(tva_applicable),
            champs_manquants=champs,
            alertes_coherence=alertes,
            source=source_donnees,
            audit_payload=payload,
        )

        return EtatProfilTarifairePersiste(
            organization_id=org_id,
            profil=profil,
            resultat=resultat,
            date_creation=date_creation,
            date_mise_a_jour=date_mise_a_jour,
            date_expiration_grace=date_expiration_grace,
        )