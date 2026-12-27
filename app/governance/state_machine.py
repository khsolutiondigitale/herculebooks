from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from app.security.auth_context import AuthenticatedActor
from app.security.rbac import MFA_REQUIRED_ROLES, Role


class ReviewStatus(str, Enum):
    """États de gouvernance alignés sur 003/004."""

    BROUILLON_IA = "BROUILLON_IA"
    A_REVISER = "A_REVISER"
    PRE_VALIDE_AUTO = "PRE_VALIDE_AUTO"
    VALIDE_EXPERT = "VALIDE_EXPERT"
    CONTRE_PASSE = "CONTRE_PASSE"


ALLOWED_TRANSITIONS: dict[tuple[ReviewStatus, ReviewStatus], frozenset[str]] = {
    (ReviewStatus.BROUILLON_IA, ReviewStatus.A_REVISER): frozenset(
        {Role.OPERATEUR.value, Role.EXPERT_COMPTABLE.value, Role.SYSTEM_WORKER.value}
    ),
    (ReviewStatus.BROUILLON_IA, ReviewStatus.PRE_VALIDE_AUTO): frozenset(
        {Role.OPERATEUR.value, Role.SYSTEM_WORKER.value}
    ),
    (ReviewStatus.A_REVISER, ReviewStatus.BROUILLON_IA): frozenset(
        {Role.OPERATEUR.value, Role.EXPERT_COMPTABLE.value}
    ),
    (ReviewStatus.A_REVISER, ReviewStatus.PRE_VALIDE_AUTO): frozenset(
        {Role.OPERATEUR.value, Role.EXPERT_COMPTABLE.value}
    ),
    (ReviewStatus.PRE_VALIDE_AUTO, ReviewStatus.A_REVISER): frozenset(
        {Role.OPERATEUR.value, Role.EXPERT_COMPTABLE.value, Role.SYSTEM_WORKER.value}
    ),
    (ReviewStatus.PRE_VALIDE_AUTO, ReviewStatus.VALIDE_EXPERT): frozenset(
        {Role.EXPERT_COMPTABLE.value}
    ),
    (ReviewStatus.A_REVISER, ReviewStatus.VALIDE_EXPERT): frozenset(
        {Role.EXPERT_COMPTABLE.value}
    ),
    (ReviewStatus.VALIDE_EXPERT, ReviewStatus.CONTRE_PASSE): frozenset(
        {Role.EXPERT_COMPTABLE.value, Role.ADMIN_ORG.value}
    ),
}

FINAL_STATES: frozenset[ReviewStatus] = frozenset({ReviewStatus.CONTRE_PASSE})


class TransitionError(PermissionError):
    """Levée lorsqu'une transition d'état comptable/IA est interdite."""


@dataclass(frozen=True)
class TransitionResult:
    """Résultat validé d'une transition d'état."""

    previous_status: ReviewStatus
    new_status: ReviewStatus
    actor_id: str
    organization_id: str
    transitioned_at: datetime
    reason: str | None = None
    requires_reversal_entry: bool = False


def _coerce_review_status(value: str | ReviewStatus) -> ReviewStatus:
    if isinstance(value, ReviewStatus):
        return value
    return ReviewStatus(str(value).strip().upper())


def validate_transition(
    *,
    current_status: str | ReviewStatus,
    target_status: str | ReviewStatus,
    actor: AuthenticatedActor,
    target_organization_id: str,
    reason: str | None = None,
    transitioned_at: datetime | None = None,
) -> TransitionResult:
    """
    Valide strictement une transition de gouvernance :
    - Cloisonnement par organization_id.
    - Interdiction de toute modification directe sur VALIDE_EXPERT (sauf CONTRE_PASSE).
    - Interdiction de toute sortie depuis CONTRE_PASSE.
    - Visa VALIDE_EXPERT réservé à EXPERT_COMPTABLE avec MFA vérifiée.
    """
    if str(actor.organization_id).strip() != str(target_organization_id).strip():
        raise TransitionError("Organisation non concordante pour la transition.")

    current = _coerce_review_status(current_status)
    target = _coerce_review_status(target_status)

    if current in FINAL_STATES:
        raise TransitionError("État final CONTRE_PASSE : aucune transition autorisée.")

    if current == ReviewStatus.VALIDE_EXPERT and target != ReviewStatus.CONTRE_PASSE:
        raise TransitionError(
            "Pièce VALIDE_EXPERT verrouillée : modification directe interdite, contre-passation obligatoire."
        )

    allowed_roles = ALLOWED_TRANSITIONS.get((current, target))
    if not allowed_roles:
        raise TransitionError(
            f"Transition interdite : {current.value} -> {target.value}."
        )

    actor_roles = {r.upper() for r in actor.roles}
    if not (actor_roles & allowed_roles):
        raise TransitionError(
            f"Rôle insuffisant pour la transition {current.value} -> {target.value}."
        )

    if target == ReviewStatus.VALIDE_EXPERT:
        if Role.EXPERT_COMPTABLE.value not in actor_roles:
            raise TransitionError("Seul un EXPERT_COMPTABLE peut apposer le visa.")
        if not actor.mfa_verified:
            raise TransitionError("MFA obligatoire pour valider en VALIDE_EXPERT.")

    if target == ReviewStatus.CONTRE_PASSE:
        if not reason or not reason.strip():
            raise TransitionError("Motif obligatoire pour une contre-passation.")
        if (actor_roles & MFA_REQUIRED_ROLES) and not actor.mfa_verified:
            raise TransitionError("MFA obligatoire pour contre-passer une pièce.")

    timestamp = transitioned_at or datetime.now(timezone.utc)
    return TransitionResult(
        previous_status=current,
        new_status=target,
        actor_id=actor.actor_id,
        organization_id=actor.organization_id,
        transitioned_at=timestamp,
        reason=reason.strip() if reason else None,
        requires_reversal_entry=(target == ReviewStatus.CONTRE_PASSE),
    )
