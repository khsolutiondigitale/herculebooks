from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from .audit_adapter import MandateAuditRecorder
from .domain import (
    ActionAudit,
    Cabinet,
    DossierGelEcritureError,
    InitiateurMandat,
    IsolationViolationError,
    JournalAuditAppendOnly,
    MandatCabinet,
    MandatConflictError,
    NiveauAccesMandat,
    Organisation,
    StatutAbonnement,
    StatutCompteCabinet,
    StatutDossier,
    StatutMandat,
)
from .postgres_profil_tarifaire import PostgresProfilTarifaireStore
from .repository import InMemoryMandateRepository, MandateRepository
from .siret_pricing import (
    ProfilSiretInput,
    RegimeTva,
    ResultatTarificationSiret,
    StatutTarification,
    TarificationSiretResolver,
)


@dataclass
class TenancyMandateService:
    audit: JournalAuditAppendOnly
    repository: MandateRepository = field(default_factory=InMemoryMandateRepository)
    postgres_audit: MandateAuditRecorder | None = None
    tarification_resolver: TarificationSiretResolver = field(
        default_factory=TarificationSiretResolver
    )
    profil_tarifaire_store: PostgresProfilTarifaireStore | None = field(
        default=None,
        repr=False,
    )
    profils_tarifaires: dict[UUID, ProfilSiretInput] = field(
        default_factory=dict,
        repr=False,
    )
    dernier_resultat_tarifaire: dict[UUID, ResultatTarificationSiret] = field(
        default_factory=dict,
        repr=False,
    )

    @property
    def cabinets(self) -> dict[UUID, Cabinet]:
        if isinstance(self.repository, InMemoryMandateRepository):
            return self.repository.cabinets
        raise AttributeError("Accès direct à .cabinets réservé au dépôt mémoire.")

    @property
    def organisations(self) -> dict[UUID, Organisation]:
        if isinstance(self.repository, InMemoryMandateRepository):
            return self.repository.organisations
        raise AttributeError("Accès direct à .organisations réservé au dépôt mémoire.")

    @property
    def mandats(self) -> dict[UUID, MandatCabinet]:
        if isinstance(self.repository, InMemoryMandateRepository):
            return self.repository.mandats
        raise AttributeError("Accès direct à .mandats réservé au dépôt mémoire.")

    def _enregistrer_audit(
        self,
        *,
        organization_id: UUID,
        cabinet_id: UUID | None,
        acteur_id: UUID,
        action: ActionAudit,
        cible_type: str,
        cible_id: str,
        avant_etat: dict[str, Any] | None,
        apres_etat: dict[str, Any] | None,
    ) -> None:
        self.audit.enregistrer(
            organization_id=organization_id,
            cabinet_id=cabinet_id,
            acteur_id=acteur_id,
            action=action,
            cible_type=cible_type,
            cible_id=cible_id,
            avant_etat=avant_etat,
            apres_etat=apres_etat,
        )
        if self.postgres_audit is not None:
            self.postgres_audit.enregistrer_transition(
                organization_id=organization_id,
                cabinet_id=cabinet_id,
                acteur_id=acteur_id,
                action=action.value,
                mandat_id=cible_id,
                avant_etat=avant_etat,
                apres_etat=apres_etat,
            )

    def creer_cabinet(self, *, nom: str, siren: str, acteur_id: UUID) -> Cabinet:
        cabinet = Cabinet(
            id=uuid4(),
            nom=nom.strip(),
            siren=siren.strip(),
            statut_compte=StatutCompteCabinet.ACTIF,
            date_creation=datetime.now(timezone.utc),
        )
        self.repository.save_cabinet(cabinet)
        self._enregistrer_audit(
            organization_id=cabinet.id,
            cabinet_id=cabinet.id,
            acteur_id=acteur_id,
            action=ActionAudit.CABINET_CREE,
            cible_type="Cabinet",
            cible_id=str(cabinet.id),
            avant_etat=None,
            apres_etat={"nom": cabinet.nom, "siren": cabinet.siren, "gratuit": True},
        )
        return cabinet

    def creer_organisation(
        self,
        *,
        siret: str,
        raison_sociale: str,
        acteur_id: UUID,
        ca_annuel_ht: Decimal | None = None,
        nb_salaries: int | None = None,
        regime_tva: RegimeTva | None = None,
        forme_juridique: str | None = None,
        est_entite_liee_groupe: bool = False,
        source_donnees: str = "SIRET_SEUL",
    ) -> Organisation:
        profil = ProfilSiretInput(
            siret=siret.strip(),
            ca_annuel_ht=ca_annuel_ht,
            nb_salaries=nb_salaries,
            regime_tva=regime_tva,
            forme_juridique=forme_juridique,
            est_entite_liee_groupe=est_entite_liee_groupe,
            source_donnees=source_donnees,
        )
        resultat_tarif = self.tarification_resolver.resoudre(profil)
        org = Organisation(
            id=uuid4(),
            siret=resultat_tarif.siret,
            raison_sociale=raison_sociale.strip(),
            statut_dossier=StatutDossier.ACTIF,
            statut_abonnement=StatutAbonnement.ACTIF,
            date_creation=datetime.now(timezone.utc),
        )
        self.repository.save_organisation(org)
        self.profils_tarifaires[org.id] = profil
        self.dernier_resultat_tarifaire[org.id] = resultat_tarif
        if self.profil_tarifaire_store is not None:
            self.profil_tarifaire_store.sauvegarder(
                organization_id=org.id,
                profil=profil,
                resultat=resultat_tarif,
            )

        apres_etat = {
            "siret": org.siret,
            "statut_dossier": org.statut_dossier.value,
            "tarification": resultat_tarif.audit_payload,
        }
        self._enregistrer_audit(
            organization_id=org.id,
            cabinet_id=None,
            acteur_id=acteur_id,
            action=ActionAudit.ORGANISATION_CREEE,
            cible_type="Organisation",
            cible_id=str(org.id),
            avant_etat=None,
            apres_etat=apres_etat,
        )
        if self.postgres_audit is not None:
            self.postgres_audit.enregistrer_transition(
                organization_id=org.id,
                cabinet_id=None,
                acteur_id=acteur_id,
                action="ABONNEMENT_TARIF_CALCULE",
                mandat_id=str(org.id),
                avant_etat=None,
                apres_etat=resultat_tarif.audit_payload,
            )
        return org

    def completer_profil_tarifaire(
        self,
        *,
        organization_id: UUID,
        acteur_id: UUID,
        ca_annuel_ht: Decimal | None = None,
        nb_salaries: int | None = None,
        regime_tva: RegimeTva | None = None,
        forme_juridique: str | None = None,
        est_entite_liee_groupe: bool | None = None,
        source_donnees: str = "COMPLEMENT_UTILISATEUR",
    ) -> ResultatTarificationSiret:
        org = self._organisation_requise(organization_id)
        etat_persiste = (
            self.profil_tarifaire_store.charger(organization_id)
            if self.profil_tarifaire_store is not None
            else None
        )
        precedent = self.dernier_resultat_tarifaire.get(org.id) or (
            etat_persiste.resultat if etat_persiste is not None else None
        )
        avant_etat = precedent.audit_payload if precedent is not None else None

        profil_actuel = self.profils_tarifaires.get(
            org.id,
            etat_persiste.profil if etat_persiste is not None else ProfilSiretInput(siret=org.siret),
        )
        profil_maj = ProfilSiretInput(
            siret=org.siret,
            ca_annuel_ht=(
                ca_annuel_ht if ca_annuel_ht is not None else profil_actuel.ca_annuel_ht
            ),
            nb_salaries=(
                nb_salaries if nb_salaries is not None else profil_actuel.nb_salaries
            ),
            regime_tva=regime_tva if regime_tva is not None else profil_actuel.regime_tva,
            forme_juridique=(
                forme_juridique
                if forme_juridique is not None
                else profil_actuel.forme_juridique
            ),
            est_entite_liee_groupe=(
                est_entite_liee_groupe
                if est_entite_liee_groupe is not None
                else profil_actuel.est_entite_liee_groupe
            ),
            source_donnees=source_donnees,
            jours_depuis_creation=profil_actuel.jours_depuis_creation,
        )

        resultat = self.tarification_resolver.resoudre(profil_maj)
        self.profils_tarifaires[org.id] = profil_maj
        self.dernier_resultat_tarifaire[org.id] = resultat
        if self.profil_tarifaire_store is not None:
            self.profil_tarifaire_store.sauvegarder(
                organization_id=org.id,
                profil=profil_maj,
                resultat=resultat,
            )

        if self.postgres_audit is not None:
            self.postgres_audit.enregistrer_transition(
                organization_id=org.id,
                cabinet_id=None,
                acteur_id=acteur_id,
                action="ABONNEMENT_PROFIL_COMPLETE",
                mandat_id=str(org.id),
                avant_etat=avant_etat,
                apres_etat=resultat.audit_payload,
            )

        return resultat

    def inviter_mandat(
        self,
        *,
        organization_id: UUID,
        cabinet_id: UUID,
        initiateur: InitiateurMandat,
        niveau_acces: NiveauAccesMandat,
        acteur_id: UUID,
    ) -> MandatCabinet:
        self._verifier_existence(organization_id, cabinet_id)
        mandat = MandatCabinet(
            id=uuid4(),
            organization_id=organization_id,
            cabinet_id=cabinet_id,
            initiateur=initiateur,
            statut_mandat=StatutMandat.INVITE,
            niveau_acces=niveau_acces,
            date_effet=datetime.now(timezone.utc),
        )
        self.repository.save_mandat(mandat)
        self._enregistrer_audit(
            organization_id=organization_id,
            cabinet_id=cabinet_id,
            acteur_id=acteur_id,
            action=ActionAudit.MANDAT_INVITE,
            cible_type="MandatCabinet",
            cible_id=str(mandat.id),
            avant_etat=None,
            apres_etat={"statut": mandat.statut_mandat.value, "acces": mandat.niveau_acces.value},
        )
        return mandat

    def activer_mandat(self, *, mandat_id: UUID, acteur_id: UUID) -> MandatCabinet:
        courant = self._mandat_requis(mandat_id)
        if courant.niveau_acces == NiveauAccesMandat.LECTURE_ECRITURE:
            for autre in self.repository.list_mandats_organisation(courant.organization_id):
                if (
                    autre.id != courant.id
                    and autre.statut_mandat == StatutMandat.ACTIF
                    and autre.niveau_acces == NiveauAccesMandat.LECTURE_ECRITURE
                ):
                    raise MandatConflictError(
                        "Un seul mandat actif en lecture_ecriture est autorise par organisation."
                    )

        actif = MandatCabinet(
            id=courant.id,
            organization_id=courant.organization_id,
            cabinet_id=courant.cabinet_id,
            initiateur=courant.initiateur,
            statut_mandat=StatutMandat.ACTIF,
            niveau_acces=courant.niveau_acces,
            date_effet=datetime.now(timezone.utc),
            date_fin=None,
        )
        self.repository.save_mandat(actif)
        self._enregistrer_audit(
            organization_id=actif.organization_id,
            cabinet_id=actif.cabinet_id,
            acteur_id=acteur_id,
            action=ActionAudit.MANDAT_ACTIVE,
            cible_type="MandatCabinet",
            cible_id=str(actif.id),
            avant_etat={"statut": courant.statut_mandat.value},
            apres_etat={"statut": actif.statut_mandat.value, "acces": actif.niveau_acces.value},
        )
        return actif

    def revoquer_mandat(self, *, mandat_id: UUID, acteur_id: UUID) -> MandatCabinet:
        courant = self._mandat_requis(mandat_id)
        revoque = MandatCabinet(
            id=courant.id,
            organization_id=courant.organization_id,
            cabinet_id=courant.cabinet_id,
            initiateur=courant.initiateur,
            statut_mandat=StatutMandat.REVOQUE,
            niveau_acces=NiveauAccesMandat.LECTURE_SEULE,
            date_effet=courant.date_effet,
            date_fin=datetime.now(timezone.utc),
        )
        self.repository.save_mandat(revoque)
        self._enregistrer_audit(
            organization_id=revoque.organization_id,
            cabinet_id=revoque.cabinet_id,
            acteur_id=acteur_id,
            action=ActionAudit.MANDAT_REVOQUE,
            cible_type="MandatCabinet",
            cible_id=str(revoque.id),
            avant_etat={"statut": courant.statut_mandat.value},
            apres_etat={"statut": revoque.statut_mandat.value},
        )
        return revoque

    def changer_statut_abonnement(
        self,
        *,
        organization_id: UUID,
        nouveau_statut: StatutAbonnement,
        acteur_id: UUID,
    ) -> Organisation:
        org = self._organisation_requise(organization_id)
        nouveau_dossier = (
            StatutDossier.LECTURE_GEL_ECRITURE
            if nouveau_statut == StatutAbonnement.IMPAYE_SUSPENDU
            else StatutDossier.ACTIF
            if nouveau_statut == StatutAbonnement.ACTIF
            else StatutDossier.CLOTURE
        )
        maj = Organisation(
            id=org.id,
            siret=org.siret,
            raison_sociale=org.raison_sociale,
            statut_dossier=nouveau_dossier,
            statut_abonnement=nouveau_statut,
            date_creation=org.date_creation,
        )
        self.repository.save_organisation(maj)
        self._enregistrer_audit(
            organization_id=org.id,
            cabinet_id=None,
            acteur_id=acteur_id,
            action=ActionAudit.ABONNEMENT_STATUT_CHANGE,
            cible_type="Organisation",
            cible_id=str(org.id),
            avant_etat={
                "abonnement": org.statut_abonnement.value,
                "dossier": org.statut_dossier.value,
            },
            apres_etat={
                "abonnement": maj.statut_abonnement.value,
                "dossier": maj.statut_dossier.value,
            },
        )
        return maj

    def verifier_droit_ecriture_client(self, *, organization_id: UUID) -> None:
        org = self._organisation_requise(organization_id)
        if org.statut_dossier == StatutDossier.LECTURE_GEL_ECRITURE:
            raise DossierGelEcritureError(
                "Dossier en lecture_gel_ecriture : consultation et export maintenus, ecriture bloquee."
            )

        etat = (
            self.profil_tarifaire_store.charger(organization_id)
            if self.profil_tarifaire_store is not None
            else None
        )
        resultat_tarif = self.dernier_resultat_tarifaire.get(organization_id) or (
            etat.resultat if etat is not None else None
        )
        if (
            resultat_tarif is not None
            and resultat_tarif.statut_tarif == StatutTarification.EN_ATTENTE_VALIDATION
        ):
            raise DossierGelEcritureError(
                "Profil tarifaire en attente de validation (incoherence fiscale) : ecriture bloquee."
            )
        if etat is not None and etat.est_expire():
            raise DossierGelEcritureError(
                "Delai de grace de 7 jours expire pour completer le profil tarifaire : ecriture bloquee."
            )

    def verifier_mandat_cabinet(
        self,
        *,
        organization_id: UUID,
        cabinet_id: UUID,
        exiger_ecriture: bool = False,
    ) -> MandatCabinet:
        for mandat in self.repository.list_mandats_organisation(organization_id):
            if (
                mandat.cabinet_id == cabinet_id
                and mandat.statut_mandat == StatutMandat.ACTIF
            ):
                if exiger_ecriture and mandat.niveau_acces != NiveauAccesMandat.LECTURE_ECRITURE:
                    raise IsolationViolationError("Mandat actif en lecture seule.")
                return mandat
        raise IsolationViolationError("Aucun mandat actif pour ce cabinet sur cette organisation.")

    def _verifier_existence(self, organization_id: UUID, cabinet_id: UUID) -> None:
        self._organisation_requise(organization_id)
        if self.repository.get_cabinet(cabinet_id) is None:
            raise IsolationViolationError("Cabinet introuvable.")

    def _organisation_requise(self, organization_id: UUID) -> Organisation:
        org = self.repository.get_organisation(organization_id)
        if org is None:
            raise IsolationViolationError("Organisation introuvable.")
        return org

    def _mandat_requis(self, mandat_id: UUID) -> MandatCabinet:
        mandat = self.repository.get_mandat(mandat_id)
        if mandat is None:
            raise IsolationViolationError("Mandat introuvable.")
        return mandat