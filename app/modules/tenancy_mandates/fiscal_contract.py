from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

QUANT_CENT = Decimal("0.01")


class NaturePersonne(str, Enum):
    MORALE = "MORALE"
    PHYSIQUE = "PHYSIQUE"


class StatutDirigeant(str, Enum):
    ASSIMILE_SALARIE = "ASSIMILE_SALARIE"
    TNS = "TNS"
    MICRO = "MICRO"
    AUTRE = "AUTRE"


class RegimeTVA(str, Enum):
    FRANCHISE_BASE = "FRANCHISE_BASE"
    REEL_SIMPLIFIE = "REEL_SIMPLIFIE"
    REEL_NORMAL = "REEL_NORMAL"
    MINI_REEL = "MINI_REEL"
    EXONERE = "EXONERE"


class RegimeImposition(str, Enum):
    IS = "IS"
    IR_BIC = "IR_BIC"
    IR_BNC = "IR_BNC"
    IR_BA = "IR_BA"
    MICRO = "MICRO"
    EXONERE = "EXONERE"


class PeriodiciteDeclarative(str, Enum):
    MENSUEL = "MENSUEL"
    TRIMESTRIEL = "TRIMESTRIEL"
    SEMESTRIEL = "SEMESTRIEL"
    ANNUEL = "ANNUEL"


class DomaineReglementaire(str, Enum):
    TVA = "TVA"
    SOCIAL = "SOCIAL"
    IS = "IS"
    IR = "IR"
    AIDES = "AIDES"
    ALTERNANCE = "ALTERNANCE"
    TAXES = "TAXES"


class SourceProfil(str, Enum):
    MANUEL = "MANUEL"
    IA_PROPOSITION_VALIDEE = "IA_PROPOSITION_VALIDEE"
    IMPORT_LEGAL = "IMPORT_LEGAL"


class ContratFiscalError(ValueError):
    """Erreur de validation ou de cohérence du contrat fiscal/social."""


@dataclass(frozen=True)
class ProfilEntiteFiscal:
    """Contrat verrouillé décrivant le statut, les régimes, les périodicités et les volumes."""

    organization_id: UUID
    nature_personne: NaturePersonne
    forme_juridique: str
    statut_dirigeant: StatutDirigeant
    assujetti_tva: bool
    regime_tva: RegimeTVA
    periodicite_tva: PeriodiciteDeclarative
    regime_imposition: RegimeImposition
    periodicite_impot: PeriodiciteDeclarative
    periodicite_social: PeriodiciteDeclarative
    ca_annuel_ht: Decimal = Decimal("0.00")
    masse_salariale_annuelle: Decimal = Decimal("0.00")
    effectif_etp: Decimal = Decimal("0.00")
    nb_alternants: int = 0
    est_entite_liee_groupe: bool = False
    dispositifs_actifs: tuple[str, ...] = ()
    source_mise_a_jour: SourceProfil = SourceProfil.MANUEL

    def __post_init__(self) -> None:
        forme = self.forme_juridique.strip().upper()
        if not forme:
            raise ContratFiscalError("forme_juridique obligatoire.")
        if self.ca_annuel_ht < 0 or self.masse_salariale_annuelle < 0 or self.effectif_etp < 0:
            raise ContratFiscalError("Les montants et effectifs ne peuvent pas être négatifs.")
        if self.nb_alternants < 0:
            raise ContratFiscalError("nb_alternants ne peut pas être négatif.")

        # Règles de cohérence bloquantes (anti-hallucination IA)
        if not self.assujetti_tva and self.regime_tva not in {
            RegimeTVA.FRANCHISE_BASE,
            RegimeTVA.EXONERE,
        }:
            raise ContratFiscalError(
                "Incohérence : entité non assujettie à la TVA avec un régime réel/mini-réel."
            )
        if self.assujetti_tva and self.regime_tva == RegimeTVA.EXONERE:
            raise ContratFiscalError(
                "Incohérence : assujetti_tva=True incompatible avec regime_tva=EXONERE."
            )
        if self.nature_personne == NaturePersonne.MORALE and self.regime_imposition in {
            RegimeImposition.IR_BNC,
            RegimeImposition.IR_BA,
            RegimeImposition.MICRO,
        }:
            raise ContratFiscalError(
                "Incohérence : personne morale incompatible avec IR_BNC/IR_BA/MICRO."
            )
        if self.statut_dirigeant == StatutDirigeant.MICRO and self.regime_imposition != RegimeImposition.MICRO:
            raise ContratFiscalError(
                "Incohérence : statut_dirigeant=MICRO exige regime_imposition=MICRO."
            )

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "organization_id": str(self.organization_id),
            "nature_personne": self.nature_personne.value,
            "forme_juridique": self.forme_juridique.strip().upper(),
            "statut_dirigeant": self.statut_dirigeant.value,
            "assujetti_tva": self.assujetti_tva,
            "regime_tva": self.regime_tva.value,
            "periodicite_tva": self.periodicite_tva.value,
            "regime_imposition": self.regime_imposition.value,
            "periodicite_impot": self.periodicite_impot.value,
            "periodicite_social": self.periodicite_social.value,
            "ca_annuel_ht": f"{self.ca_annuel_ht.quantize(QUANT_CENT):.2f}",
            "masse_salariale_annuelle": f"{self.masse_salariale_annuelle.quantize(QUANT_CENT):.2f}",
            "effectif_etp": f"{self.effectif_etp.quantize(QUANT_CENT):.2f}",
            "nb_alternants": self.nb_alternants,
            "est_entite_liee_groupe": self.est_entite_liee_groupe,
            "dispositifs_actifs": list(self.dispositifs_actifs),
            "source_mise_a_jour": self.source_mise_a_jour.value,
        }


@dataclass(frozen=True)
class BaremeReglementaire:
    """Règle versionnée et datée (jamais codée en dur dans les moteurs de calcul)."""

    id: UUID
    code_regle: str
    domaine: DomaineReglementaire
    version: str
    date_effet: date
    date_fin: date | None = None
    regle_json: dict[str, Any] = field(default_factory=dict)
    source_ref: str | None = None

    def __post_init__(self) -> None:
        if not self.code_regle.strip():
            raise ContratFiscalError("code_regle obligatoire.")
        if not self.version.strip():
            raise ContratFiscalError("version obligatoire.")
        if self.date_fin is not None and self.date_fin < self.date_effet:
            raise ContratFiscalError("date_fin doit être >= date_effet.")

    def est_applicable(self, date_reference: date) -> bool:
        if date_reference < self.date_effet:
            return False
        if self.date_fin is not None and date_reference > self.date_fin:
            return False
        return True

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "code_regle": self.code_regle,
            "domaine": self.domaine.value,
            "version": self.version,
            "date_effet": self.date_effet.isoformat(),
            "date_fin": self.date_fin.isoformat() if self.date_fin else None,
            "source_ref": self.source_ref,
        }


def selectionner_bareme_actif(
    baremes: list[BaremeReglementaire],
    *,
    code_regle: str,
    date_reference: date,
) -> BaremeReglementaire:
    """Sélectionne le barème applicable à date_reference (le plus récent si plusieurs)."""
    candidats = [
        b
        for b in baremes
        if b.code_regle == code_regle and b.est_applicable(date_reference)
    ]
    if not candidats:
        raise ContratFiscalError(
            f"Aucun barème actif pour {code_regle!r} à la date {date_reference.isoformat()}."
        )
    candidats.sort(key=lambda b: (b.date_effet, b.version), reverse=True)
    return candidats[0]
