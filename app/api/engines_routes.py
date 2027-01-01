from __future__ import annotations

import base64
import os
import tempfile
from contextlib import nullcontext
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.governance import AuditLogger
from app.modules.tenancy_mandates.accounting_ledger import (
    EcritureBloqueeError,
    MoteurEcrituresComptables,
)
from app.modules.tenancy_mandates.crm_bank_engine import (
    DocumentCommercialCandidat,
    MoteurCRMBanqueIA,
    MouvementBancaireCandidat,
)
from app.modules.tenancy_mandates.fiscal_contract import (
    BaremeReglementaire,
    DomaineReglementaire,
    NaturePersonne,
    PeriodiciteDeclarative,
    ProfilEntiteFiscal,
    RegimeImposition,
    RegimeTVA,
    StatutDirigeant,
)
from app.modules.tenancy_mandates.fiscal_social_engine import MoteurFiscalSocial
from app.modules.tenancy_mandates.ingestion_ia import PipelineIngestionIA
from app.modules.tenancy_mandates.mail_collector import (
    ClientMailLecture,
    CollecteurMailIngestion,
)
from app.modules.tenancy_mandates.tva_ca3_engine import MoteurTVACA3
from app.security import (
    AuthContextError,
    AuthenticatedActor,
    EnvironmentMode,
    PermissionDeniedError,
    Role,
    authorize_action,
    resolve_actor_context,
)


class ProfilFiscalPayload(BaseModel):
    nature_personne: NaturePersonne = NaturePersonne.MORALE
    forme_juridique: str = "SASU"
    statut_dirigeant: StatutDirigeant = StatutDirigeant.ASSIMILE_SALARIE
    assujetti_tva: bool = True
    regime_tva: RegimeTVA = RegimeTVA.REEL_NORMAL
    periodicite_tva: PeriodiciteDeclarative = PeriodiciteDeclarative.MENSUEL
    regime_imposition: RegimeImposition = RegimeImposition.IS
    periodicite_impot: PeriodiciteDeclarative = PeriodiciteDeclarative.TRIMESTRIEL
    periodicite_social: PeriodiciteDeclarative = PeriodiciteDeclarative.MENSUEL
    ca_annuel_ht: Decimal = Decimal("0.00")
    masse_salariale_annuelle: Decimal = Decimal("0.00")
    effectif_etp: Decimal = Decimal("0.00")
    nb_alternants: int = 0
    dispositifs_actifs: list[str] = Field(default_factory=list)
    est_entite_liee_groupe: bool = False


class BaremePayload(BaseModel):
    id: UUID
    code_regle: str
    domaine: DomaineReglementaire
    version: str
    date_effet: date
    date_fin: date | None = None
    regle_json: dict[str, Any] = Field(default_factory=dict)


class CA3Request(BaseModel):
    periode: str
    date_ecriture: date
    bareme_version: str = "2026.1"
    profil: ProfilFiscalPayload


class FiscalSocialRequest(BaseModel):
    periode: str
    date_reference: date
    profil: ProfilFiscalPayload
    baremes: list[BaremePayload] = Field(default_factory=list)
    resultat_comptable_annuel_estime: Decimal = Decimal("0.00")
    charges_non_deductibles_annuelles: Decimal = Decimal("0.00")
    subventions_a_deduire_annuelles: Decimal = Decimal("0.00")
    dividendes_distribues_periode: Decimal = Decimal("0.00")


class ComptabiliserDocRequest(BaseModel):
    compte_produit_ou_charge: str = "706000"
    compte_tva: str = "445710"


class CandidatDocPayload(BaseModel):
    id: UUID
    tiers_id: UUID
    type_document: str
    numero_document: str
    montant_ttc: Decimal
    date_emission: date
    compte_tiers_pcg: str
    raison_sociale: str
    statut: str


class RapprochementRequest(BaseModel):
    periode_reglement: str
    mouvement_id: UUID
    reference_externe: str
    date_operation: date
    libelle_banque: str
    montant: Decimal
    sens: str
    compte_banque_pcg: str = "512000"
    candidats: list[CandidatDocPayload] = Field(default_factory=list)


class IngestionPieceRequest(BaseModel):
    acteur_id: UUID
    source_type: str = Field(min_length=1, max_length=32)
    nom_fichier: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=128)
    contenu_base64: str = Field(min_length=1)
    periode_cible: str = Field(min_length=1, max_length=16)
    source_ref: str | None = Field(default=None, max_length=255)
    texte_ocr: str | None = None
    auto_creer_brouillard: bool = True


class ValidationPieceRequest(BaseModel):
    acteur_id: UUID
    montant_ht: str | None = None
    montant_tva: str | None = None
    montant_ttc: str | None = None
    journal: str | None = Field(default=None, max_length=8)
    periode_cible: str | None = Field(default=None, max_length=16)
    date_document: str | None = None
    compte_charge_pcg: str | None = Field(default=None, max_length=16)
    compte_tva_pcg: str | None = Field(default=None, max_length=16)
    compte_tiers_pcg: str | None = Field(default=None, max_length=16)

class RejetPieceRequest(BaseModel):
    acteur_id: UUID


class SynchroMailRequest(BaseModel):
    acteur_id: UUID
    periode_cible: str = Field(min_length=1, max_length=16)
    mot_de_passe_override: str | None = None


def _to_profil(organization_id: UUID, p: ProfilFiscalPayload) -> ProfilEntiteFiscal:
    return ProfilEntiteFiscal(
        organization_id=organization_id,
        nature_personne=p.nature_personne,
        forme_juridique=p.forme_juridique,
        statut_dirigeant=p.statut_dirigeant,
        assujetti_tva=p.assujetti_tva,
        regime_tva=p.regime_tva,
        periodicite_tva=p.periodicite_tva,
        regime_imposition=p.regime_imposition,
        periodicite_impot=p.periodicite_impot,
        periodicite_social=p.periodicite_social,
        ca_annuel_ht=p.ca_annuel_ht,
        masse_salariale_annuelle=p.masse_salariale_annuelle,
        effectif_etp=p.effectif_etp,
        nb_alternants=p.nb_alternants,
        dispositifs_actifs=tuple(p.dispositifs_actifs),
        est_entite_liee_groupe=p.est_entite_liee_groupe,
    )


def _to_baremes(items: list[BaremePayload]) -> list[BaremeReglementaire]:
    return [
        BaremeReglementaire(
            id=b.id,
            code_regle=b.code_regle,
            domaine=b.domaine,
            version=b.version,
            date_effet=b.date_effet,
            date_fin=b.date_fin,
            regle_json=b.regle_json,
        )
        for b in items
    ]


def _actor_id_to_uuid(raw_actor_id: str) -> UUID:
    try:
        return UUID(raw_actor_id)
    except ValueError:
        return uuid5(NAMESPACE_URL, f"actor:{raw_actor_id}")


def _serialiser_resultat(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return _serialiser_resultat(asdict(obj))
    if isinstance(obj, dict):
        return {str(k): _serialiser_resultat(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_serialiser_resultat(v) for v in obj]
    if isinstance(obj, UUID):
        return str(obj)
    if isinstance(obj, Decimal):
        return format(obj, "f")
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, Path):
        return str(obj)
    return obj


def build_engines_router(
    *,
    tenant_conn_provider: Callable[[UUID], Any],
    ledger_provider: Callable[[Any], MoteurEcrituresComptables],
    org_exists_provider: Callable[[UUID], bool],
    env_mode: EnvironmentMode = EnvironmentMode.DEV,
    jwt_secret: str | None = None,
    audit_logger: AuditLogger | None = None,
    ingestion_stockage_dir: Path | None = None,
    mail_client_provider: Callable[[], ClientMailLecture] | None = None,
) -> APIRouter:
    router = APIRouter(tags=["engines"])
    logger = audit_logger or AuditLogger(allow_memory_fallback=True)

    def _verifier_org(organization_id: UUID) -> None:
        if not org_exists_provider(organization_id):
            raise HTTPException(status_code=404, detail="Organisation introuvable.")

    def _resoudre_acteur(
        *,
        organization_id: UUID,
        authorization: str | None,
        x_actor_id: str | None,
        action: str,
        required: bool = True,
        acteur_id_payload: UUID | None = None,
    ) -> UUID | None:
        if env_mode == EnvironmentMode.DEV and not authorization:
            raw_actor = x_actor_id or (str(acteur_id_payload) if acteur_id_payload else None)
            if not raw_actor:
                if not required:
                    return None
                raise HTTPException(status_code=400, detail="En-tête X-Actor-Id requis.")
            try:
                actor_uuid = UUID(raw_actor)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="X-Actor-Id invalide.") from exc
            if acteur_id_payload is not None and actor_uuid != acteur_id_payload:
                raise HTTPException(
                    status_code=403,
                    detail="Incohérence entre l'acteur authentifié et acteur_id.",
                )
            dev_actor = AuthenticatedActor(
                actor_id=str(actor_uuid),
                organization_id=str(organization_id),
                roles=frozenset({Role.EXPERT_COMPTABLE.value}),
                mfa_verified=True,
            )
            try:
                authorize_action(dev_actor, action, target_organization_id=str(organization_id))
            except PermissionDeniedError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            return actor_uuid

        headers: dict[str, str] = {}
        if authorization:
            headers["Authorization"] = authorization
        if x_actor_id:
            headers["X-Actor-Id"] = x_actor_id

        try:
            actor = resolve_actor_context(
                headers,
                env_mode=env_mode,
                jwt_secret=jwt_secret,
            )
            authorize_action(actor, action, target_organization_id=str(organization_id))
        except AuthContextError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except PermissionDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        resolved_uuid = _actor_id_to_uuid(actor.actor_id)
        if acteur_id_payload is not None and resolved_uuid != acteur_id_payload:
            raise HTTPException(
                status_code=403,
                detail="Incohérence entre l'acteur authentifié et acteur_id.",
            )
        return resolved_uuid

    def _tracer_audit(
        *,
        organization_id: UUID,
        acteur_id: UUID,
        entity_type: str,
        entity_id: str,
        action: str,
        payload: dict[str, Any],
        rule_version: str = "2026.1",
    ) -> None:
        try:
            logger.append(
                organization_id=str(organization_id),
                entity_type=entity_type,
                entity_id=entity_id,
                action=action,
                actor_type="EXPERT",
                actor_id=str(acteur_id),
                payload=payload,
                rule_version=rule_version,
                prefer_memory_fallback=True,
            )
        except Exception:
            pass

    def _resoudre_stockage_dir() -> Path:
        if ingestion_stockage_dir is not None:
            return ingestion_stockage_dir
        base = Path(os.getenv("HERCULBOOKS_INGESTION_DIR", tempfile.gettempdir()))
        return base / "herculbooks_pieces"

    def _executer_avec_contexte_rls(
        conn: Any,
        organization_id: UUID,
        fn: Callable[[], Any],
    ) -> Any:
        had_autocommit = bool(getattr(conn, "autocommit", False))
        tx_ctx = conn.transaction() if had_autocommit else nullcontext()
        try:
            with tx_ctx:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT set_config('app.current_org_id', %s, true);",
                        (str(organization_id),),
                    )
                return fn()
        finally:
            if had_autocommit:
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT set_config('app.current_org_id', '', false);"
                        )
                except Exception:
                    pass

    @router.post("/organisations/{organization_id}/tva/ca3/calcul")
    def ca3_calcul(
        organization_id: UUID,
        payload: CA3Request,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        if authorization or (env_mode != EnvironmentMode.DEV and x_actor_id):
            _resoudre_acteur(
                organization_id=organization_id,
                authorization=authorization,
                x_actor_id=x_actor_id,
                action="tva.ca3.read",
                required=False,
            )
        with tenant_conn_provider(organization_id) as conn:
            moteur = MoteurTVACA3(conn=conn, moteur_compta=ledger_provider(conn))
            res = moteur.calculer_ca3(
                profil=_to_profil(organization_id, payload.profil),
                periode=payload.periode,
            )
            return res.to_dict()

    @router.post("/organisations/{organization_id}/tva/ca3/liquidation")
    def ca3_liquidation(
        organization_id: UUID,
        payload: CA3Request,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        acteur_id = _resoudre_acteur(
            organization_id=organization_id,
            authorization=authorization,
            x_actor_id=x_actor_id,
            action="tva.ca3.liquidate",
            required=True,
        )
        assert acteur_id is not None
        with tenant_conn_provider(organization_id) as conn:
            moteur = MoteurTVACA3(conn=conn, moteur_compta=ledger_provider(conn))
            try:
                res = moteur.generer_od_liquidation(
                    profil=_to_profil(organization_id, payload.profil),
                    periode=payload.periode,
                    acteur_id=acteur_id,
                    date_ecriture=payload.date_ecriture,
                    bareme_version=payload.bareme_version,
                )
            except EcritureBloqueeError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            data = res.to_dict()
            _tracer_audit(
                organization_id=organization_id,
                acteur_id=acteur_id,
                entity_type="tva_ca3_liquidation",
                entity_id=payload.periode,
                action="CA3_LIQUIDATED",
                payload={"periode": payload.periode, "bareme_version": payload.bareme_version},
                rule_version=payload.bareme_version,
            )
            return data

    @router.post("/organisations/{organization_id}/fiscal-social/bilan")
    def fiscal_social_bilan(
        organization_id: UUID,
        payload: FiscalSocialRequest,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        if authorization or (env_mode != EnvironmentMode.DEV and x_actor_id):
            _resoudre_acteur(
                organization_id=organization_id,
                authorization=authorization,
                x_actor_id=x_actor_id,
                action="fiscal_social.read",
                required=False,
            )
        with tenant_conn_provider(organization_id) as conn:
            moteur = MoteurFiscalSocial(conn=conn, moteur_compta=ledger_provider(conn))
            res = moteur.calculer_bilan(
                profil=_to_profil(organization_id, payload.profil),
                baremes=_to_baremes(payload.baremes),
                periode=payload.periode,
                date_reference=payload.date_reference,
                resultat_comptable_annuel_estime=payload.resultat_comptable_annuel_estime,
                charges_non_deductibles_annuelles=payload.charges_non_deductibles_annuelles,
                subventions_a_deduire_annuelles=payload.subventions_a_deduire_annuelles,
                dividendes_distribues_periode=payload.dividendes_distribues_periode,
            )
            return res.to_dict()

    @router.post("/organisations/{organization_id}/fiscal-social/ecritures")
    def fiscal_social_ecritures(
        organization_id: UUID,
        payload: FiscalSocialRequest,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        acteur_id = _resoudre_acteur(
            organization_id=organization_id,
            authorization=authorization,
            x_actor_id=x_actor_id,
            action="fiscal_social.post_entries",
            required=True,
        )
        assert acteur_id is not None
        with tenant_conn_provider(organization_id) as conn:
            moteur = MoteurFiscalSocial(conn=conn, moteur_compta=ledger_provider(conn))
            res = moteur.generer_ecritures_et_snapshot(
                profil=_to_profil(organization_id, payload.profil),
                baremes=_to_baremes(payload.baremes),
                periode=payload.periode,
                date_reference=payload.date_reference,
                acteur_id=acteur_id,
                resultat_comptable_annuel_estime=payload.resultat_comptable_annuel_estime,
                charges_non_deductibles_annuelles=payload.charges_non_deductibles_annuelles,
                subventions_a_deduire_annuelles=payload.subventions_a_deduire_annuelles,
                dividendes_distribues_periode=payload.dividendes_distribues_periode,
            )
            data = res.to_dict()
            _tracer_audit(
                organization_id=organization_id,
                acteur_id=acteur_id,
                entity_type="fiscal_social_snapshot",
                entity_id=payload.periode,
                action="FISCAL_SOCIAL_POSTED",
                payload={"periode": payload.periode},
            )
            return data

    @router.post("/organisations/{organization_id}/crm/documents/{document_id}/comptabiliser")
    def crm_comptabiliser_document(
        organization_id: UUID,
        document_id: UUID,
        payload: ComptabiliserDocRequest,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, str]:
        _verifier_org(organization_id)
        acteur_id = _resoudre_acteur(
            organization_id=organization_id,
            authorization=authorization,
            x_actor_id=x_actor_id,
            action="crm.document.post",
            required=True,
        )
        assert acteur_id is not None
        with tenant_conn_provider(organization_id) as conn:
            moteur = MoteurCRMBanqueIA(conn=conn, moteur_compta=ledger_provider(conn))
            try:
                ecriture_id = moteur.comptabiliser_document(
                    organization_id=organization_id,
                    acteur_id=acteur_id,
                    document_id=document_id,
                    compte_produit_ou_charge=payload.compte_produit_ou_charge,
                    compte_tva=payload.compte_tva,
                )
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            _tracer_audit(
                organization_id=organization_id,
                acteur_id=acteur_id,
                entity_type="crm_document",
                entity_id=str(document_id),
                action="DOCUMENT_POSTED",
                payload={"ecriture_comptable_id": str(ecriture_id)},
            )
            return {"document_id": str(document_id), "ecriture_comptable_id": str(ecriture_id)}

    @router.post("/organisations/{organization_id}/banque/rapprocher")
    def banque_rapprocher(
        organization_id: UUID,
        payload: RapprochementRequest,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        acteur_id = _resoudre_acteur(
            organization_id=organization_id,
            authorization=authorization,
            x_actor_id=x_actor_id,
            action="bank.reconcile",
            required=True,
        )
        assert acteur_id is not None
        with tenant_conn_provider(organization_id) as conn:
            moteur = MoteurCRMBanqueIA(conn=conn, moteur_compta=ledger_provider(conn))
            mvt = MouvementBancaireCandidat(
                id=payload.mouvement_id,
                reference_externe=payload.reference_externe,
                date_operation=payload.date_operation,
                libelle_banque=payload.libelle_banque,
                montant=payload.montant,
                sens=payload.sens,
                compte_banque_pcg=payload.compte_banque_pcg,
            )
            candidats = [
                DocumentCommercialCandidat(
                    id=c.id,
                    tiers_id=c.tiers_id,
                    type_document=c.type_document,
                    numero_document=c.numero_document,
                    montant_ttc=c.montant_ttc,
                    date_emission=c.date_emission,
                    compte_tiers_pcg=c.compte_tiers_pcg,
                    raison_sociale=c.raison_sociale,
                    statut=c.statut,
                )
                for c in payload.candidats
            ]
            res = moteur.rapprocher_mouvement(
                organization_id=organization_id,
                acteur_id=acteur_id,
                periode_reglement=payload.periode_reglement,
                mouvement=mvt,
                candidats=candidats,
            )
            _tracer_audit(
                organization_id=organization_id,
                acteur_id=acteur_id,
                entity_type="bank_movement",
                entity_id=str(res.mouvement_id),
                action="BANK_RECONCILED",
                payload={"statut": res.statut_rapprochement},
            )
            return {
                "mouvement_id": str(res.mouvement_id),
                "document_commercial_id": (
                    str(res.document_commercial_id) if res.document_commercial_id else None
                ),
                "statut_rapprochement": res.statut_rapprochement,
                "score_confiance_ia": f"{res.score_confiance_ia:.3f}",
                "ecriture_reglement_id": (
                    str(res.ecriture_reglement_id) if res.ecriture_reglement_id else None
                ),
                "motif": res.motif,
            }

    @router.post("/organisations/{organization_id}/ingestion/pieces")
    def ingerer_piece_ia(
        organization_id: UUID,
        payload: IngestionPieceRequest,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        acteur_id = _resoudre_acteur(
            organization_id=organization_id,
            authorization=authorization,
            x_actor_id=x_actor_id,
            action="ingestion.piece.create",
            required=True,
            acteur_id_payload=payload.acteur_id,
        )
        assert acteur_id is not None

        try:
            contenu_bytes = base64.b64decode(payload.contenu_base64, validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="contenu_base64 invalide.") from exc

        if not contenu_bytes:
            raise HTTPException(
                status_code=400,
                detail="Le contenu décodé du fichier est vide.",
            )

        nom_fichier = Path(payload.nom_fichier).name
        if not nom_fichier:
            raise HTTPException(status_code=400, detail="nom_fichier invalide.")

        with tenant_conn_provider(organization_id) as conn:
            moteur = ledger_provider(conn)
            stockage_dir = _resoudre_stockage_dir()
            stockage_dir.mkdir(parents=True, exist_ok=True)

            pipeline = PipelineIngestionIA(
                conn=conn,
                moteur_compta=moteur,
                stockage_dir=stockage_dir,
            )

            try:
                res = _executer_avec_contexte_rls(
                    conn,
                    organization_id,
                    lambda: pipeline.ingerere_piece(
                        organization_id=organization_id,
                        acteur_id=acteur_id,
                        source_type=payload.source_type,
                        nom_fichier=nom_fichier,
                        mime_type=payload.mime_type,
                        contenu_bytes=contenu_bytes,
                        periode_cible=payload.periode_cible,
                        source_ref=payload.source_ref,
                        texte_ocr=payload.texte_ocr,
                        auto_creer_brouillard=payload.auto_creer_brouillard,
                    ),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            piece_id = getattr(res, "piece_id", None)
            statut = getattr(res, "statut_traitement", None)
            _tracer_audit(
                organization_id=organization_id,
                acteur_id=acteur_id,
                entity_type="piece_justificative",
                entity_id=str(piece_id) if piece_id is not None else "",
                action="INGESTION_PIECE_CREATED",
                payload={
                    "statut": statut,
                    "periode_cible": payload.periode_cible,
                    "nom_fichier": nom_fichier,
                },
            )
            return _serialiser_resultat(res)



    @router.get("/organisations/{organization_id}/ingestion/pieces")
    def lister_pieces_ia(
        organization_id: UUID,
        statut: str = Query(default="A_REVISER", max_length=32),
        limite: int = Query(default=50, ge=1, le=200),
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        acteur_id = _resoudre_acteur(
            organization_id=organization_id, authorization=authorization,
            x_actor_id=x_actor_id, action="ingestion.piece.list", required=True)
        assert acteur_id is not None
        with tenant_conn_provider(organization_id) as conn:
            pipeline = PipelineIngestionIA(
                conn=conn, moteur_compta=ledger_provider(conn),
                stockage_dir=_resoudre_stockage_dir())
            try:
                pieces = _executer_avec_contexte_rls(
                    conn, organization_id,
                    lambda: pipeline.lister_pieces(
                        organization_id=organization_id, statut=statut, limite=limite))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"statut": statut, "total": len(pieces),
                    "pieces": _serialiser_resultat(pieces)}

    @router.post("/organisations/{organization_id}/ingestion/pieces/{piece_id}/valider")
    def valider_piece_ia(
        organization_id: UUID,
        piece_id: UUID,
        payload: ValidationPieceRequest,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        acteur_id = _resoudre_acteur(
            organization_id=organization_id, authorization=authorization,
            x_actor_id=x_actor_id, action="ingestion.piece.validate",
            required=True, acteur_id_payload=payload.acteur_id)
        assert acteur_id is not None
        corrections = {k: v for k, v in payload.model_dump().items()
                       if k != "acteur_id" and v is not None}
        with tenant_conn_provider(organization_id) as conn:
            pipeline = PipelineIngestionIA(
                conn=conn, moteur_compta=ledger_provider(conn),
                stockage_dir=_resoudre_stockage_dir())
            try:
                res = _executer_avec_contexte_rls(
                    conn, organization_id,
                    lambda: pipeline.valider_piece(
                        organization_id=organization_id, acteur_id=acteur_id,
                        piece_id=piece_id, corrections=corrections))
            except ValueError as exc:
                code = 404 if str(exc) == "PIECE_INTROUVABLE" else 409
                raise HTTPException(status_code=code, detail=str(exc)) from exc
            _tracer_audit(organization_id=organization_id, acteur_id=acteur_id,
                          entity_type="piece_justificative", entity_id=str(piece_id),
                          action="INGESTION_PIECE_VALIDATED",
                          payload={"corrections": corrections})
            return _serialiser_resultat(res)

    @router.post("/organisations/{organization_id}/ingestion/pieces/{piece_id}/rejeter")
    def rejeter_piece_ia(
        organization_id: UUID,
        piece_id: UUID,
        payload: RejetPieceRequest,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        acteur_id = _resoudre_acteur(
            organization_id=organization_id, authorization=authorization,
            x_actor_id=x_actor_id, action="ingestion.piece.reject",
            required=True, acteur_id_payload=payload.acteur_id)
        assert acteur_id is not None
        with tenant_conn_provider(organization_id) as conn:
            pipeline = PipelineIngestionIA(
                conn=conn, moteur_compta=ledger_provider(conn),
                stockage_dir=_resoudre_stockage_dir())
            try:
                statut = _executer_avec_contexte_rls(
                    conn, organization_id,
                    lambda: pipeline.rejeter_piece(
                        organization_id=organization_id, piece_id=piece_id))
            except ValueError as exc:
                code = 404 if str(exc) == "PIECE_INTROUVABLE" else 409
                raise HTTPException(status_code=code, detail=str(exc)) from exc
            _tracer_audit(organization_id=organization_id, acteur_id=acteur_id,
                          entity_type="piece_justificative", entity_id=str(piece_id),
                          action="INGESTION_PIECE_REJECTED", payload={})
            return {"piece_id": str(piece_id), "statut_traitement": statut}

    @router.post("/organisations/{organization_id}/mail/boites/{boite_id}/synchroniser")
    def synchroniser_boite_mail(
        organization_id: UUID,
        boite_id: UUID,
        payload: SynchroMailRequest,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    ) -> dict[str, Any]:
        _verifier_org(organization_id)
        acteur_id = _resoudre_acteur(
            organization_id=organization_id,
            authorization=authorization,
            x_actor_id=x_actor_id,
            action="mail.boite.sync",
            required=True,
            acteur_id_payload=payload.acteur_id,
        )
        assert acteur_id is not None

        with tenant_conn_provider(organization_id) as conn:
            moteur = ledger_provider(conn)
            stockage_dir = _resoudre_stockage_dir()
            stockage_dir.mkdir(parents=True, exist_ok=True)

            pipeline = PipelineIngestionIA(
                conn=conn,
                moteur_compta=moteur,
                stockage_dir=stockage_dir,
            )
            client_mail = (
                mail_client_provider() if mail_client_provider is not None else None
            )
            collecteur = CollecteurMailIngestion(
                conn=conn,
                pipeline=pipeline,
                client_mail=client_mail,
            )

            def _run_sync() -> Any:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT actif
                        FROM public.boites_mail_config
                        WHERE id = %s AND organization_id = %s;
                        """,
                        (str(boite_id), str(organization_id)),
                    )
                    row = cur.fetchone()
                if row is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Boîte mail introuvable pour cette organisation.",
                    )
                if not bool(row[0]):
                    raise HTTPException(
                        status_code=409,
                        detail="Boîte mail inactive.",
                    )
                return collecteur.synchroniser_boite(
                    boite_id=boite_id,
                    acteur_id=acteur_id,
                    periode_cible=payload.periode_cible,
                    mot_de_passe_override=payload.mot_de_passe_override,
                )

            rapport = _executer_avec_contexte_rls(conn, organization_id, _run_sync)

            _tracer_audit(
                organization_id=organization_id,
                acteur_id=acteur_id,
                entity_type="boite_mail",
                entity_id=str(boite_id),
                action="MAIL_BOITE_SYNCED",
                payload={"periode_cible": payload.periode_cible},
            )
            return _serialiser_resultat(rapport)

    return router
