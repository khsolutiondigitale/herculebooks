from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.api.engines_routes import build_engines_router
from app.api.tenancy_routes import (
    ecrire_dossier_organisation,
    lire_dossier_organisation,
)
from app.core.audit.postgres_journal import PostgresAuditJournal
from app.core.security.webhook_signature import (
    WebhookSignatureError,
    verifier_signature_webhook,
)
from app.governance import AuditLogger
from app.integrations.entreprise.recherche_gouv import ClientRechercheEntreprises
from app.modules.tenancy_mandates.accounting_ledger import (
    EcritureBloqueeError,
    JOURNAUX_AUTORISES,
    LigneEcritureInput,
    MoteurEcrituresComptables,
    STATUTS_AUTORISES,
    calculer_balance_generale,
    calculer_grand_livre,
    calculer_synthese_etats_financiers,
    formater_balance_csv,
    formater_grand_livre_csv,
    formater_synthese_csv,
    generer_fec_lignes,
    lister_ecritures,
)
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
from app.security import EnvironmentMode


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


class LigneEcritureRequest(BaseModel):
    compte_pcg: str = Field(min_length=1, max_length=16)
    debit: Decimal = Field(default=Decimal("0.00"), ge=0)
    credit: Decimal = Field(default=Decimal("0.00"), ge=0)
    libelle_ligne: str | None = Field(default=None, max_length=255)


class EcritureComptableCreateRequest(BaseModel):
    journal_code: str = Field(min_length=2, max_length=8)
    periode: str = Field(pattern=r"^\d{4}-\d{2}$")
    date_ecriture: date
    libelle: str = Field(min_length=1, max_length=255)
    piece_ref: str | None = Field(default=None, max_length=128)
    lignes: list[LigneEcritureRequest] = Field(min_length=2)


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


def _resoudre_env_mode() -> EnvironmentMode:
    raw = (
        os.getenv("APP_ENV")
        or os.getenv("ENVIRONMENT")
        or os.getenv("HERCULE_ENV")
        or os.getenv("ENV_MODE")
        or ""
    ).strip().lower()
    if not raw:
        return EnvironmentMode.DEV
    if raw in ("prod", "production"):
        return EnvironmentMode.PROD
    if raw in ("staging", "preprod"):
        return EnvironmentMode.STAGING
    if raw in ("test", "pytest"):
        return EnvironmentMode.TEST
    return EnvironmentMode.DEV


def _construire_audit_logger(
    *,
    env_mode: EnvironmentMode,
    database_url: str,
) -> AuditLogger:
    allow_memory_fallback = env_mode in (EnvironmentMode.DEV, EnvironmentMode.TEST)
    try:
        return AuditLogger(
            connection_factory=lambda: psycopg.connect(database_url, autocommit=True),
            allow_memory_fallback=allow_memory_fallback,
        )
    except TypeError:
        return AuditLogger(allow_memory_fallback=allow_memory_fallback)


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

_env_mode = _resoudre_env_mode()
_jwt_secret = os.getenv("JWT_SECRET")
_webhook_signing_secret = os.environ.get("WEBHOOK_SIGNING_SECRET", "").strip()
_webhook_tolerance_secondes = int(os.environ.get("WEBHOOK_MAX_AGE_SECONDS", "300"))
_client_entreprises = ClientRechercheEntreprises(timeout_secondes=3.0)
_static_index = Path(__file__).resolve().parents[1] / "static" / "index.html"

_conn = psycopg.connect(_database_url, autocommit=True)
_repository = PostgresMandateRepository(conn=_conn)
_audit = _AuditMemoire()
_journal_audit = PostgresAuditJournal(conn=_conn, table_name="journal_audit")
_pg_audit = MandateAuditRecorder(journal=_journal_audit)
_audit_logger = _construire_audit_logger(env_mode=_env_mode, database_url=_database_url)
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

_moteur_compta = MoteurEcrituresComptables(
    conn=_conn,
    service=_service,
    postgres_audit=_pg_audit,
)

_garde = GardeAccesTenant(service=_service)
_audit_acteur = uuid4()
_org_demo, _cabinet_demo, _mandat_demo = _initialiser_demo(_conn, _service, _audit_acteur)

app = FastAPI(title="KH Solutions CRM Compta IA - API")
app.include_router(
    build_engines_router(
        conn_provider=lambda: _conn,
        ledger_provider=lambda conn: _moteur_compta
        if conn is _conn
        else MoteurEcrituresComptables(
            conn=conn,
            service=_service,
            postgres_audit=_pg_audit,
        ),
        org_exists_provider=lambda org_id: _service.repository.get_organisation(org_id) is not None,
        env_mode=_env_mode,
        jwt_secret=_jwt_secret,
        audit_logger=_audit_logger,
    )
)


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


def _verifier_acteur_et_org(
    *,
    organization_id: UUID,
    x_actor_id: str | None,
    x_organization_id: str | None,
    x_cabinet_id: str | None = None,
    exiger_ecriture: bool = False,
) -> UUID:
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
                exiger_ecriture=exiger_ecriture,
            )
        except IsolationViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="X-Cabinet-Id invalide.") from exc

    return acteur_id


def _valider_periode(periode: str | None) -> None:
    if periode is not None and (
        len(periode) != 7
        or periode[4] != "-"
        or not periode[:4].isdigit()
        or not periode[5:].isdigit()
    ):
        raise HTTPException(status_code=422, detail="Format de période attendu : YYYY-MM.")


def _valider_format_export(fmt: str) -> str:
    val = fmt.strip().lower()
    if val not in {"json", "csv"}:
        raise HTTPException(status_code=422, detail="Format attendu : json ou csv.")
    return val


@app.get("/")
def ui_accueil() -> FileResponse:
    if not _static_index.exists():
        raise HTTPException(status_code=404, detail="Interface web introuvable.")
    return FileResponse(_static_index)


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
    acteur_id = _verifier_acteur_et_org(
        organization_id=organization_id,
        x_actor_id=x_actor_id,
        x_organization_id=x_organization_id,
        x_cabinet_id=x_cabinet_id,
        exiger_ecriture=True,
    )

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
    acteur_id = _verifier_acteur_et_org(
        organization_id=organization_id,
        x_actor_id=x_actor_id,
        x_organization_id=x_organization_id,
    )

    try:
        facture = _moteur_facturation.emettre_facture_mensuelle(
            organization_id=organization_id,
            acteur_id=acteur_id,
            periode=periode,
        )
    except FacturationBloqueeError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc

    return JSONResponse(status_code=201, content=facture.to_dict())


def _verifier_org_header(organization_id: UUID, x_organization_id: str | None) -> None:
    if x_organization_id:
        try:
            header_org_id = UUID(x_organization_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="X-Organization-Id invalide.") from exc
        if header_org_id != organization_id:
            raise HTTPException(
                status_code=403,
                detail="X-Organization-Id incompatible avec l'organisation.",
            )


@app.get("/organisations/{organization_id}/factures/{periode}")
def get_facture(organization_id: UUID, periode: str, x_organization_id: str | None = Header(default=None)) -> JSONResponse:
    _verifier_org_header(organization_id, x_organization_id)
    facture = _moteur_facturation.recuperer_facture(
        organization_id=organization_id,
        periode=periode,
    )
    if facture is None:
        raise HTTPException(status_code=404, detail="Facture introuvable.")
    return JSONResponse(status_code=200, content=facture.to_dict())


@app.get("/organisations/{organization_id}/ecritures")
def get_lister_ecritures(
    organization_id: UUID,
    periode: str | None = None,
    journal_code: str | None = None,
    statut: str | None = None,
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    _verifier_org_header(organization_id, x_organization_id)
    org = _service.repository.get_organisation(organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organisation introuvable.")

    _valider_periode(periode)

    if journal_code is not None and journal_code.strip().upper() not in JOURNAUX_AUTORISES:
        raise HTTPException(status_code=400, detail="Journal invalide.")

    if statut is not None and statut.strip().upper() not in STATUTS_AUTORISES:
        raise HTTPException(status_code=400, detail="Statut invalide.")

    items = lister_ecritures(
        conn=_conn,
        organization_id=organization_id,
        periode=periode,
        journal_code=journal_code,
        statut=statut,
    )
    return JSONResponse(status_code=200, content={"items": items, "count": len(items)})


@app.post("/organisations/{organization_id}/ecritures")
def post_creer_ecriture(
    organization_id: UUID,
    payload: EcritureComptableCreateRequest,
    x_actor_id: str | None = Header(default=None),
    x_cabinet_id: str | None = Header(default=None),
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    acteur_id = _verifier_acteur_et_org(
        organization_id=organization_id,
        x_actor_id=x_actor_id,
        x_organization_id=x_organization_id,
        x_cabinet_id=x_cabinet_id,
        exiger_ecriture=True,
    )

    lignes = [
        LigneEcritureInput(
            compte_pcg=ligne.compte_pcg,
            debit=ligne.debit,
            credit=ligne.credit,
            libelle_ligne=ligne.libelle_ligne,
        )
        for ligne in payload.lignes
    ]

    try:
        ecriture = _moteur_compta.creer_ecriture(
            organization_id=organization_id,
            acteur_id=acteur_id,
            journal_code=payload.journal_code,
            periode=payload.periode,
            date_ecriture=payload.date_ecriture,
            libelle=payload.libelle,
            lignes=lignes,
            piece_ref=payload.piece_ref,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EcritureBloqueeError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return JSONResponse(status_code=201, content=ecriture.to_dict())


@app.post("/organisations/{organization_id}/ecritures/{ecriture_id}/valider")
def post_valider_ecriture(
    organization_id: UUID,
    ecriture_id: UUID,
    x_actor_id: str | None = Header(default=None),
    x_cabinet_id: str | None = Header(default=None),
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    acteur_id = _verifier_acteur_et_org(
        organization_id=organization_id,
        x_actor_id=x_actor_id,
        x_organization_id=x_organization_id,
        x_cabinet_id=x_cabinet_id,
        exiger_ecriture=True,
    )

    try:
        ecriture = _moteur_compta.valider_ecriture(
            organization_id=organization_id,
            ecriture_id=ecriture_id,
            acteur_id=acteur_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EcritureBloqueeError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc

    return JSONResponse(status_code=200, content=ecriture.to_dict())


@app.get("/organisations/{organization_id}/periodes/{periode}")
def get_statut_periode(
    organization_id: UUID,
    periode: str,
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    _verifier_org_header(organization_id, x_organization_id)
    _valider_periode(periode)
    try:
        etat = _moteur_compta.statut_periode(
            organization_id=organization_id,
            periode=periode,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(status_code=200, content=etat)


@app.post("/organisations/{organization_id}/periodes/{periode}/cloturer")
def post_cloturer_periode(
    organization_id: UUID,
    periode: str,
    x_actor_id: str | None = Header(default=None),
    x_cabinet_id: str | None = Header(default=None),
    x_organization_id: str | None = Header(default=None),
) -> JSONResponse:
    acteur_id = _verifier_acteur_et_org(
        organization_id=organization_id,
        x_actor_id=x_actor_id,
        x_organization_id=x_organization_id,
        x_cabinet_id=x_cabinet_id,
        exiger_ecriture=True,
    )
    _valider_periode(periode)

    try:
        etat = _moteur_compta.cloturer_periode(
            organization_id=organization_id,
            periode=periode,
            acteur_id=acteur_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EcritureBloqueeError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc

    return JSONResponse(status_code=200, content=etat)


@app.get("/organisations/{organization_id}/balance")
def get_balance_generale(
    organization_id: UUID,
    periode: str | None = None,
    inclure_brouillard: bool = False,
    format: str = "json",
    x_organization_id: str | None = Header(default=None),
) -> Response:
    _verifier_org_header(organization_id, x_organization_id)
    org = _service.repository.get_organisation(organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organisation introuvable.")
    _valider_periode(periode)
    fmt = _valider_format_export(format)

    payload = calculer_balance_generale(
        conn=_conn,
        organization_id=organization_id,
        periode=periode,
        inclure_brouillard=inclure_brouillard,
    )
    if fmt == "csv":
        suffix = periode if periode else "ALL"
        filename = f"BALANCE_{str(organization_id)[:8]}_{suffix}.csv"
        return Response(
            content=formater_balance_csv(payload).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Balance-Equilibre": "true" if payload["equilibre"] else "false",
            },
        )
    return JSONResponse(status_code=200, content=payload)


@app.get("/organisations/{organization_id}/grand-livre")
def get_grand_livre(
    organization_id: UUID,
    periode: str | None = None,
    compte_pcg: str | None = None,
    journal_code: str | None = None,
    inclure_brouillard: bool = False,
    format: str = "json",
    x_organization_id: str | None = Header(default=None),
) -> Response:
    _verifier_org_header(organization_id, x_organization_id)
    org = _service.repository.get_organisation(organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organisation introuvable.")
    _valider_periode(periode)
    if journal_code is not None and journal_code.strip().upper() not in JOURNAUX_AUTORISES:
        raise HTTPException(status_code=400, detail="Journal invalide.")
    fmt = _valider_format_export(format)

    payload = calculer_grand_livre(
        conn=_conn,
        organization_id=organization_id,
        periode=periode,
        compte_pcg=compte_pcg,
        journal_code=journal_code,
        inclure_brouillard=inclure_brouillard,
    )
    if fmt == "csv":
        suffix = periode if periode else "ALL"
        cpt_suffix = f"_{compte_pcg.strip()}" if compte_pcg else ""
        j_suffix = f"_{journal_code.strip().upper()}" if journal_code else ""
        filename = f"GRAND_LIVRE_{str(organization_id)[:8]}_{suffix}{cpt_suffix}{j_suffix}.csv"
        return Response(
            content=formater_grand_livre_csv(payload).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )
    return JSONResponse(status_code=200, content=payload)


@app.get("/organisations/{organization_id}/synthese")
def get_synthese_etats_financiers(
    organization_id: UUID,
    periode: str | None = None,
    inclure_brouillard: bool = False,
    format: str = "json",
    x_organization_id: str | None = Header(default=None),
) -> Response:
    _verifier_org_header(organization_id, x_organization_id)
    org = _service.repository.get_organisation(organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organisation introuvable.")
    _valider_periode(periode)
    fmt = _valider_format_export(format)

    payload = calculer_synthese_etats_financiers(
        conn=_conn,
        organization_id=organization_id,
        periode=periode,
        inclure_brouillard=inclure_brouillard,
    )
    if fmt == "csv":
        suffix = periode if periode else "ALL"
        filename = f"SYNTHESE_{str(organization_id)[:8]}_{suffix}.csv"
        return Response(
            content=formater_synthese_csv(payload).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )
    return JSONResponse(status_code=200, content=payload)


@app.get("/organisations/{organization_id}/fec")
def get_export_fec(
    organization_id: UUID,
    periode: str | None = None,
    x_organization_id: str | None = Header(default=None),
) -> Response:
    _verifier_org_header(organization_id, x_organization_id)
    org = _service.repository.get_organisation(organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organisation introuvable.")

    _valider_periode(periode)

    content, total_debit, total_credit = generer_fec_lignes(
        conn=_conn,
        organization_id=organization_id,
        periode=periode,
    )
    suffix = periode if periode else "ALL"
    filename = f"FEC_{str(organization_id)[:8]}_{suffix}.txt"

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-FEC-Total-Debit": f"{total_debit:.2f}",
        "X-FEC-Total-Credit": f"{total_credit:.2f}",
        "X-FEC-Equilibre": "true" if total_debit == total_credit else "false",
    }
    return Response(
        content=content.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers=headers,
    )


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
