from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
import re
from typing import Any

_SIRET_RE = re.compile(r"^\d{14}$")
_HOLDING_FORMS = {"HOLDING", "SPFPL", "SCI"}
_SEUIL_FRANCHISE_TVA_HT = Decimal("85000")


class StatutTarification(str, Enum):
    TARIF_VERROUILLE = "TARIF_VERROUILLE"
    COMPLEMENT_REQUIS = "COMPLEMENT_REQUIS"
    EN_ATTENTE_VALIDATION = "EN_ATTENTE_VALIDATION"


class RegimeTva(str, Enum):
    SANS_TVA = "SANS_TVA"
    AVEC_TVA = "AVEC_TVA"


@dataclass(frozen=True)
class ProfilSiretInput:
    siret: str
    ca_annuel_ht: Decimal | None = None
    nb_salaries: int | None = None
    regime_tva: RegimeTva | None = None
    forme_juridique: str | None = None
    est_entite_liee_groupe: bool = False
    source_donnees: str = "SIRET_SEUL"
    jours_depuis_creation: int | None = None


@dataclass(frozen=True)
class ResultatTarificationSiret:
    siret: str
    siren: str
    palier_libelle: str
    statut_tarif: StatutTarification
    tarif_mensuel_ht: Decimal
    tarif_annuel_ht: Decimal
    tva_applicable: bool
    champs_manquants: tuple[str, ...]
    alertes_coherence: tuple[str, ...]
    source: str
    audit_payload: dict[str, Any]


class TarificationSiretResolver:
    """Résolveur déterministe de tarif et quotas à partir du SIRET."""

    def __init__(
        self,
        *,
        forfait_entite_liee_ht: Decimal = Decimal("29"),
        supplement_salarie_ht: Decimal = Decimal("10"),
        delai_grace_complement_jours: int = 7,
        remise_annuelle_ratio: Decimal = Decimal("0.8333"),
    ) -> None:
        self.forfait_entite_liee_ht = forfait_entite_liee_ht
        self.supplement_salarie_ht = supplement_salarie_ht
        self.delai_grace_complement_jours = delai_grace_complement_jours
        self.remise_annuelle_ratio = remise_annuelle_ratio

    @staticmethod
    def valider_et_extraire_siren(siret: str) -> tuple[str, str]:
        cleaned = re.sub(r"\s+", "", siret or "")
        if not _SIRET_RE.match(cleaned):
            raise ValueError(f"SIRET invalide (14 chiffres attendus) : {siret!r}")
        return cleaned, cleaned[:9]

    @staticmethod
    def _base_palier_ca(ca_ht: Decimal) -> tuple[str, Decimal]:
        if ca_ht <= Decimal("100000"):
            return "Palier 1 (0 - 100k)", Decimal("50")
        if ca_ht <= Decimal("600000"):
            return "Palier 2 (100k - 600k)", Decimal("150")
        if ca_ht <= Decimal("1100000"):
            return "Palier 3 (600k - 1.1M)", Decimal("250")
        if ca_ht <= Decimal("1600000"):
            return "Palier 4 (1.1M - 1.6M)", Decimal("350")
        if ca_ht <= Decimal("2100000"):
            return "Palier 5 (1.6M - 2.1M)", Decimal("450")

        excedent = ca_ht - Decimal("2100000")
        tranches_supp = (excedent - Decimal("1")) // Decimal("500000") + 1
        base = Decimal("450") + tranches_supp * Decimal("100")
        return f"Palier 5+{int(tranches_supp)}", base

    def resoudre(self, profil: ProfilSiretInput) -> ResultatTarificationSiret:
        siret, siren = self.valider_et_extraire_siren(profil.siret)
        forme = (profil.forme_juridique or "").strip().upper()
        est_holding_ou_sci = forme in _HOLDING_FORMS

        champs_manquants: list[str] = []
        alertes: list[str] = []

        if profil.ca_annuel_ht is None:
            champs_manquants.append("ca_annuel_ht")
        if profil.nb_salaries is None:
            champs_manquants.append("nb_salaries")
        if profil.regime_tva is None:
            champs_manquants.append("regime_tva")

        nb_salaries = max(0, profil.nb_salaries or 0)
        if profil.nb_salaries is not None and profil.nb_salaries < 0:
            alertes.append("NB_SALARIES_NEGATIF")

        ca_ht = profil.ca_annuel_ht
        if ca_ht is not None and ca_ht < Decimal("0"):
            raise ValueError("Le chiffre d'affaires HT ne peut pas être négatif.")

        # Exception entité liée / holding sur CA nul
        if ca_ht == Decimal("0") and (profil.est_entite_liee_groupe or est_holding_ou_sci):
            palier_libelle = "Entité liée / Holding (CA 0)"
            base_ht = self.forfait_entite_liee_ht
            if not profil.est_entite_liee_groupe:
                alertes.append("LIEN_GROUPE_A_CONFIRMER")
                if "est_entite_liee_groupe" not in champs_manquants:
                    champs_manquants.append("est_entite_liee_groupe")
        elif ca_ht == Decimal("0"):
            palier_libelle = "CA nul sans lien groupe"
            base_ht = Decimal("50")
            alertes.append("CA_ZERO_HORS_GROUPE")
            if "ca_annuel_ht" not in champs_manquants:
                champs_manquants.append("ca_annuel_ht")
        elif ca_ht is not None:
            palier_libelle, base_ht = self._base_palier_ca(ca_ht)
        else:
            palier_libelle = "Repli provisoire (Palier 1)"
            base_ht = Decimal("50")

        tarif_mensuel_ht = (base_ht + Decimal(nb_salaries) * self.supplement_salarie_ht).quantize(
            Decimal("0.01")
        )
        tarif_annuel_ht = (tarif_mensuel_ht * Decimal("12") * self.remise_annuelle_ratio).quantize(
            Decimal("0.01")
        )

        # Cohérence TVA / CA
        regime_tva = profil.regime_tva or RegimeTva.AVEC_TVA
        if (
            regime_tva == RegimeTva.SANS_TVA
            and ca_ht is not None
            and ca_ht > _SEUIL_FRANCHISE_TVA_HT
        ):
            alertes.append("INCOHERENCE_TVA_CA")

        # Détermination du verrou final
        if alertes and any(code == "INCOHERENCE_TVA_CA" for code in alertes):
            statut_tarif = StatutTarification.EN_ATTENTE_VALIDATION
        elif champs_manquants:
            statut_tarif = StatutTarification.COMPLEMENT_REQUIS
        else:
            statut_tarif = StatutTarification.TARIF_VERROUILLE

        tva_applicable = regime_tva == RegimeTva.AVEC_TVA

        audit_payload: dict[str, Any] = {
            "siret": siret,
            "siren": siren,
            "palier": palier_libelle,
            "statut_tarif": statut_tarif.value,
            "tarif_mensuel_ht": str(tarif_mensuel_ht),
            "tarif_annuel_ht": str(tarif_annuel_ht),
            "tva_applicable": tva_applicable,
            "champs_manquants": list(champs_manquants),
            "alertes_coherence": alertes,
            "source_donnees": profil.source_donnees,
            "delai_grace_complement_jours": self.delai_grace_complement_jours,
        }

        return ResultatTarificationSiret(
            siret=siret,
            siren=siren,
            palier_libelle=palier_libelle,
            statut_tarif=statut_tarif,
            tarif_mensuel_ht=tarif_mensuel_ht,
            tarif_annuel_ht=tarif_annuel_ht,
            tva_applicable=tva_applicable,
            champs_manquants=tuple(champs_manquants),
            alertes_coherence=tuple(alertes),
            source=profil.source_donnees,
            audit_payload=audit_payload,
        )