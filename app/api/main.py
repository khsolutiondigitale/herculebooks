from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.tenancy_routes import (
    ecrire_dossier_organisation,
    lire_dossier_organisation,
)
from app.core.audit.postgres_journal import PostgresAuditJournal
from app.core.security.webhook_signature import (
    WebhookSignatureError,
    verifier_signature_webhook,
)
from app.integrations.entreprise.recherche_gouv import ClientRechercheEntreprises
from app.modules.tenancy_mandates.audit_adapter import MandateAuditRecorder
from app.modules.tenancy_mandates.billing_engine import (
    FacturationBloqueeError,
    MoteurFacturationAbonnement,
)
from app.modules.tenancy_mandates.domain import (
    InitiateurMandat,
    IsolationViolationError,
    NiveauAccesMandat,
)
from app.modules.tenancy_mandates.permissions import GardeAccesTenant
from app.modules.tenancy_mandates.postgres_profil_tarifaire import (
    PostgresProfilTarifaireStore,
)
from app.modules.tenancy_mandates.postgres_repository import PostgresMandateRepository
from app.modules.tenancy_mandates.service import TenancyMandateService
from app.modules.tenancy_mandates.siret_pricing import RegimeTva
from app.modules.tenancy_mandates.subscription_webhooks import (
    GestionnaireWebhooksAbonnement,
)


class ProfilTarifairePatchRequest(BaseModel):
    ca_annuel_ht: Decimal | None = Field(default=None, ge=0)
    nb_salaries: int | None = Field(default=None, ge=0)
    regime_tva: RegimeTva | None = None
    forme_juridique: str | None = None
    est_entite_liee_groupe: bool | None = None


class WebhookPaiementRequest(BaseModel):
    event_id: str = Field(min_length=1, max_length=128)
    organization_id: UUID
    type_evenement: str = Field(min_length=1, max_length=64)
    reference_externe: str | None = Field(default=None, max_length=128)


def _charger_dotenv() -> None:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        ligne = line.strip()
        if not ligne or ligne.startswith("#") or "=" not in ligne:
            continue
        cle, valeur = ligne.split("=", 1)
        os.environ.setdefault(cle.strip(), valeur.strip().strip('"').strip("'"))


@dataclass
class _AuditMemoire:
    entries: list[dict[str, Any]] = field(default_factory=list)

    def enregistrer(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def _initialiser_demo(
    conn: Any,
    service: TenancyMandateService,
    acteur_id: UUID,
) -> tuple[Any, Any, Any]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM organisations WHERE siret = %s LIMIT 1",
            ("12345678900014",),
        )
        org_row = cur.fetchone()
        cur.execute(
            "SELECT id FROM cabinets WHERE siren = %s LIMIT 1",
            ("123456789",),
        )
        cab_row = cur.fetchone()

    if org_row and cab_row:
        org_id = org_row[0]
        cab_id = cab_row[0]
        org_demo = service.repository.get_organisation(org_id)
        cabinet_demo = service.repository.get_cabinet(cab_id)
        mandats = service.repository.list_mandats_organisation(org_id)
        mandat_demo = next((m for m in mandats if m.cabinet_id == cab_id), None)
        if org_demo and cabinet_demo and mandat_demo:
            return org_demo, cabinet_demo, mandat_demo

    org_demo = service.creer_organisation(
        siret="12345678900014",
        raison_sociale="Demo Organisation",
        acteur_id=acteur_id,
    )
    cabinet_demo = service.creer_cabinet(
        nom="Cabinet Demo",
        siren="123456789",
        acteur_id=acteur_id,
    )
    mandat_demo = service.inviter_mandat(
        organization_id=org_demo.id,
        cabinet_id=cabinet_demo.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_SEULE,
        acteur_id=acteur_id,
    )
    service.activer_mandat(mandat_id=mandat_demo.id, acteur_id=acteur_id)
    return org_demo, cabinet_demo, mandat_demo


_charger_dotenv()
_database_url = os.environ.get("DATABASE_URL")
if not _database_url:
    raise RuntimeError("DATABASE_URL manquant dans .env ou l'environnement.")

_webhook_signing_secret = os.environ.get("WEBHOOK_SIGNING_SECRET", "").strip()
_webhook_tolerance_secondes = int(os.environ.get("WEBHOOK_MAX_AGE_SECONDS", "300"))
_client_entreprises = ClientRechercheEntreprises(timeout_secondes=3.0)

_conn = psycopg.connect(_database_url, autocommit=True)
_repository = PostgresMandateRepository(conn=_conn)
_audit = _AuditMemoire()
_journal_audit = PostgresAuditJournal(conn=_conn, table_name="journal_audit")
_pg_audit = MandateAuditRecorder(journal=_journal_audit)
_profil_tarifaire_store = PostgresProfilTarifaireStore(conn=_conn, delai_grace_jours=7)

_service = TenancyMandateService(
    audit=_audit,
    repository=_repository,
    postgres_audit=_pg_audit,
    profil_tarifaire_store=_profil_tarifaire_store,
)

_moteur_facturation = MoteurFacturationAbonnement(
    conn=_conn,
    profil_store=_profil_tarifaire_store,
    postgres_audit=_pg_audit,
)

_gestionnaire_webhooks = GestionnaireWebhooksAbonnement(
    conn=_conn,
    service=_service,
    postgres_audit=_pg_audit,
)

_garde = GardeAccesTenant(service=_service)
_audit_acteur = uuid4()
_org_demo, _cabinet_demo, _mandat_demo = _initialiser_demo(_conn, _service, _audit_acteur)

app = FastAPI(title="KH Solutions CRM Compta IA - API")


def _headers(
    x_actor_id: str | None,
    x_cabinet_id: str | None,
    x_organization_id: str | None,
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if x_actor_id:
        headers["X-Actor-Id"] = x_actor_id
    if x_cabinet_id:
        headers["X-Cabinet-Id"] = x_cabinet_id
    if x_organization_id:
        headers["X-Organization-Id"] = x_organization_id
    return headers


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "storage": "postgres",
        "demo_org_id": str(_org_demo.id),
        "demo_cabinet_id": str(_cabinet_demo.id),
        "demo_actor_id": str(_audit_acteur),
    }


@app.get("/entreprises/{siret}/enrichir")
def get_enrichir_entreprise(
    siret: str,
    x_actor_id: str | None = Header(default=None),
) -> JSONResponse:
    if not x_actor_id:
        raise HTTPException(status_code=401, detail="X-Actor-Id requis.")
    try:
        UUID(x_actor_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="X-Actor-Id invalide.") from exc

    info = _client_entreprises.rechercher_par_siret(siret)
    if info is None:
        raise HTTPException(
            status_code=404,
            detail="Entreprise introuvable ou service externe indisponible.",
        )

    return JSONResponse(
        status_code=200,
        content={
            "siret": info.siret,
            "siren": info.siren,
            "raison_sociale": info.raison_sociale,
            "forme_juridique": info.forme_juridique,
            "tranche_effectif": info.tranche_effectif,
            "etat_administratif": info.etat_administratif,
            "source": info.source,
        },
    )


@app.get("/organisations/{organization_id}/dossier")
def get_dossier(
    organization_id: UUID,
    x_actor_id: str | None = Header(default=None),
    x_cabinet_id: str | None = Header(default=None),
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    res = lire_dossier_organisation(
        garde=_garde,
        headers=_headers(x_actor_id, x_cabinet_id, x_organization_id),
        organization_id=organization_id,
    )
    return JSONResponse(status_code=res.status_code, content=res.payload)


@app.post("/organisations/{organization_id}/dossier")
def post_dossier(
    organization_id: UUID,
    x_actor_id: str | None = Header(default=None),
    x_cabinet_id: str | None = Header(default=None),
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    res = ecrire_dossier_organisation(
        garde=_garde,
        headers=_headers(x_actor_id, x_cabinet_id, x_organization_id),
        organization_id=organization_id,
    )
    return JSONResponse(status_code=res.status_code, content=res.payload)


@app.get("/organisations/{organization_id}/profil-tarifaire")
def get_profil_tarifaire(
    organization_id: UUID,
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    if x_organization_id:
        try:
            header_org_id = UUID(x_organization_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="X-Organization-Id invalide.") from exc
        if header_org_id != organization_id:
            raise HTTPException(status_code=403, detail="X-Organization-Id discordant.")

    etat = _profil_tarifaire_store.charger(organization_id)
    if etat is None:
        raise HTTPException(status_code=404, detail="Profil tarifaire introuvable.")

    res = etat.resultat
    return JSONResponse(
        status_code=200,
        content={
            "organization_id": str(organization_id),
            "siret": res.siret,
            "siren": res.siren,
            "palier": res.palier_libelle,
            "statut_tarif": res.statut_tarif.value,
            "tarif_mensuel_ht": str(res.tarif_mensuel_ht),
            "tarif_annuel_ht": str(res.tarif_annuel_ht),
            "tva_applicable": res.tva_applicable,
            "champs_manquants": list(res.champs_manquants),
            "alertes_coherence": list(res.alertes_coherence),
            "date_expiration_grace": (
                etat.date_expiration_grace.isoformat()
                if etat.date_expiration_grace is not None
                else None
            ),
            "grace_expiree": etat.est_expire(),
        },
    )


@app.patch("/organisations/{organization_id}/profil-tarifaire")
def patch_profil_tarifaire(
    organization_id: UUID,
    payload: ProfilTarifairePatchRequest,
    x_actor_id: str | None = Header(default=None),
    x_cabinet_id: str | None = Header(default=None),
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    if not x_actor_id:
        raise HTTPException(status_code=401, detail="X-Actor-Id requis.")
    try:
        acteur_id = UUID(x_actor_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="X-Actor-Id invalide.") from exc

    if x_organization_id:
        try:
            header_org_id = UUID(x_organization_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="X-Organization-Id invalide.") from exc
        if header_org_id != organization_id:
            raise HTTPException(status_code=403, detail="X-Organization-Id discordant.")

    if x_cabinet_id:
        try:
            cabinet_id = UUID(x_cabinet_id)
            _service.verifier_mandat_cabinet(
                organization_id=organization_id,
                cabinet_id=cabinet_id,
                exiger_ecriture=True,
            )
        except IsolationViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="X-Cabinet-Id invalide.") from exc

    try:
        resultat = _service.completer_profil_tarifaire(
            organization_id=organization_id,
            acteur_id=acteur_id,
            ca_annuel_ht=payload.ca_annuel_ht,
            nb_salaries=payload.nb_salaries,
            regime_tva=payload.regime_tva,
            forme_juridique=payload.forme_juridique,
            est_entite_liee_groupe=payload.est_entite_liee_groupe,
        )
    except IsolationViolationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    etat = _profil_tarifaire_store.charger(organization_id)
    return JSONResponse(
        status_code=200,
        content={
            "organization_id": str(organization_id),
            "siret": resultat.siret,
            "siren": resultat.siren,
            "palier": resultat.palier_libelle,
            "statut_tarif": resultat.statut_tarif.value,
            "tarif_mensuel_ht": str(resultat.tarif_mensuel_ht),
            "tarif_annuel_ht": str(resultat.tarif_annuel_ht),
            "tva_applicable": resultat.tva_applicable,
            "champs_manquants": list(resultat.champs_manquants),
            "alertes_coherence": list(resultat.alertes_coherence),
            "date_expiration_grace": (
                etat.date_expiration_grace.isoformat()
                if etat is not None and etat.date_expiration_grace is not None
                else None
            ),
            "grace_expiree": etat.est_expire() if etat is not None else False,
        },
    )


@app.post("/organisations/{organization_id}/factures/{periode}/emettre")
def post_emettre_facture(
    organization_id: UUID,
    periode: str,
    x_actor_id: str | None = Header(default=None),
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    if not x_actor_id:
        raise HTTPException(status_code=401, detail="X-Actor-Id requis.")
    try:
        acteur_id = UUID(x_actor_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="X-Actor-Id invalide.") from exc

    if x_organization_id:
        try:
            if UUID(x_organization_id) != organization_id:
                raise HTTPException(status_code=403, detail="X-Organization-Id discordant.")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="X-Organization-Id invalide.") from exc

    try:
        facture = _moteur_facturation.emettre_facture_mensuelle(
            organization_id=organization_id,
            acteur_id=acteur_id,
            periode=periode,
        )
    except FacturationBloqueeError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc

    return JSONResponse(status_code=201, content=facture.to_dict())


@app.get("/organisations/{organization_id}/factures/{periode}")
def get_facture(organization_id: UUID, periode: str) -> JSONResponse:
    facture = _moteur_facturation.recuperer_facture(
        organization_id=organization_id,
        periode=periode,
    )
    if facture is None:
        raise HTTPException(status_code=404, detail="Facture introuvable.")
    return JSONResponse(status_code=200, content=facture.to_dict())


@app.post("/webhooks/paiement")
async def post_webhook_paiement(
    request: Request,
    payload: WebhookPaiementRequest,
    x_actor_id: str | None = Header(default=None),
    x_webhook_signature: str | None = Header(default=None),
) -> JSONResponse:
    if not x_actor_id:
        raise HTTPException(status_code=401, detail="X-Actor-Id requis.")
    try:
        acteur_id = UUID(x_actor_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="X-Actor-Id invalide.") from exc

    if _webhook_signing_secret:
        raw_body = await request.body()
        try:
            verifier_signature_webhook(
                secret=_webhook_signing_secret,
                raw_body=raw_body,
                header_signature=x_webhook_signature,
                tolerance_secondes=_webhook_tolerance_secondes,
            )
        except WebhookSignatureError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    try:
        resultat = _gestionnaire_webhooks.traiter_evenement(
            event_id=payload.event_id,
            organization_id=payload.organization_id,
            type_evenement=payload.type_evenement,
            acteur_id=acteur_id,
            reference_externe=payload.reference_externe,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return JSONResponse(
        status_code=200,
        content={
            "event_id": resultat.event_id,
            "organization_id": str(resultat.organization_id),
            "type_evenement": resultat.type_evenement,
            "statut_abonnement": resultat.statut_abonnement,
            "statut_dossier": resultat.statut_dossier,
            "deja_traite": resultat.deja_traite,
        },
    )