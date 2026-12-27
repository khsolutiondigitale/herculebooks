from __future__ import annotations

from enum import Enum
from typing import Iterable

from .auth_context import AuthenticatedActor


class Role(str, Enum):
    """Rôles RBAC applicatifs."""

    LECTEUR = "LECTEUR"
    OPERATEUR = "OPERATEUR"
    ADMIN_ORG = "ADMIN_ORG"
    EXPERT_COMPTABLE = "EXPERT_COMPTABLE"
    SYSTEM_WORKER = "SYSTEM_WORKER"


MFA_REQUIRED_ROLES: frozenset[str] = frozenset(
    {Role.ADMIN_ORG.value, Role.EXPERT_COMPTABLE.value}
)

SENSITIVE_ACTIONS: dict[str, frozenset[str]] = {
    "invoice.validate_expert": frozenset({Role.EXPERT_COMPTABLE.value}),
    "invoice.reverse": frozenset({Role.EXPERT_COMPTABLE.value, Role.ADMIN_ORG.value}),
    "fiscal_profile.override": frozenset({Role.EXPERT_COMPTABLE.value, Role.ADMIN_ORG.value}),
    "gateway.webhook_ingest": frozenset({Role.SYSTEM_WORKER.value, Role.ADMIN_ORG.value}),
    "org.manage_users": frozenset({Role.ADMIN_ORG.value}),
}


class PermissionDeniedError(PermissionError):
    """Levée lorsque le rôle, l'organisation ou la MFA ne permet pas l'action."""


def require_role(actor: AuthenticatedActor, allowed_roles: Iterable[str | Role]) -> None:
    """Vérifie que l'acteur possède au moins un rôle autorisé."""
    allowed = {r.value if isinstance(r, Role) else str(r).upper() for r in allowed_roles}
    actor_roles = {r.upper() for r in actor.roles}
    if not (actor_roles & allowed):
        raise PermissionDeniedError("Rôle insuffisant pour cette action.")


def authorize_action(
    actor: AuthenticatedActor,
    action: str,
    *,
    target_organization_id: str | None = None,
) -> None:
    """
    Contrôle complet d'autorisation :
    1. Cloisonnement strict par organization_id.
    2. Vérification RBAC selon l'action.
    3. Exigence MFA sur les rôles sensibles (EXPERT_COMPTABLE / ADMIN_ORG).
    """
    if target_organization_id is not None:
        if str(actor.organization_id).strip() != str(target_organization_id).strip():
            raise PermissionDeniedError(
                "Accès refusé : organisation cible différente de l'organisation authentifiée."
            )

    allowed_roles = SENSITIVE_ACTIONS.get(action)
    if allowed_roles is None:
        require_role(
            actor,
            (
                Role.OPERATEUR,
                Role.ADMIN_ORG,
                Role.EXPERT_COMPTABLE,
                Role.SYSTEM_WORKER,
            ),
        )
        return

    require_role(actor, allowed_roles)

    actor_roles = {r.upper() for r in actor.roles}
    if (actor_roles & MFA_REQUIRED_ROLES) and not actor.mfa_verified:
        raise PermissionDeniedError(
            "Authentification MFA obligatoire pour cette action sensible."
        )
