from __future__ import annotations

from .domain import EntreeJournalAudit, calculer_hash_audit


def verifier_chaine_audit(entrees: list[EntreeJournalAudit]) -> tuple[bool, str | None]:
    """Vérifie l'intégrité complète d'un journal d'audit chaîné en SHA-256."""
    hash_attendu_precedent = "GENESIS"

    for index, entree in enumerate(entrees):
        if entree.hash_precedent != hash_attendu_precedent:
            return False, f"Cassure de chaînage à l'entrée {index} (id={entree.id})."

        hash_calcule = calculer_hash_audit(
            entree_id=entree.id,
            organization_id=entree.organization_id,
            cabinet_id=entree.cabinet_id,
            acteur_id=entree.acteur_id,
            action=entree.action,
            cible_type=entree.cible_type,
            cible_id=entree.cible_id,
            avant_etat=entree.avant_etat,
            apres_etat=entree.apres_etat,
            horodatage_utc=entree.horodatage_utc,
            hash_precedent=entree.hash_precedent,
        )
        if entree.hash_chainage != hash_calcule:
            return False, f"Altération du contenu à l'entrée {index} (id={entree.id})."

        hash_attendu_precedent = entree.hash_chainage

    return True, None