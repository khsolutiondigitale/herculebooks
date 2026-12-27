from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping
from uuid import UUID


class EnvironmentMode(str, Enum):
    """Environnements d'exécution supportés."""

    PROD = "prod"
    STAGING = "staging"
    DEV = "dev"
    TEST = "test"


class AuthContextError(PermissionError):
    """Levée lorsque l'authentification ou le contexte organisationnel est invalide."""


@dataclass(frozen=True)
class AuthenticatedActor:
    """Identité vérifiée portée par le contexte de requête."""

    actor_id: str
    organization_id: str
    roles: frozenset[str]
    mfa_verified: bool = False
    auth_method: str = "bearer_hs256"
    claims: Mapping[str, Any] = field(default_factory=dict)

    def has_role(self, role: str) -> bool:
        return role.upper() in {r.upper() for r in self.roles}


def get_environment_mode() -> EnvironmentMode:
    """Détermine l'environnement courant (par défaut 'prod' par sécurité)."""
    raw = (
        os.getenv("APP_ENV")
        or os.getenv("ENVIRONMENT")
        or os.getenv("HERCULE_ENV")
        or "prod"
    ).strip().lower()

    if raw in ("prod", "production"):
        return EnvironmentMode.PROD
    if raw in ("staging", "preprod"):
        return EnvironmentMode.STAGING
    if raw in ("test", "pytest"):
        return EnvironmentMode.TEST
    return EnvironmentMode.DEV


def _normalize_uuid(value: str, field_name: str) -> str:
    try:
        return str(UUID(str(value).strip()))
    except (ValueError, TypeError) as exc:
        raise AuthContextError(f"{field_name} doit être un UUID valide.") from exc


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _verify_hs256_jwt(token: str, secret: str) -> dict[str, Any]:
    """Vérifie un jeton JWT HS256 minimal (header.payload.signature + exp)."""
    parts = token.split(".")
    if len(parts) != 3:
        raise AuthContextError("Format de jeton invalide.")

    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:
        raise AuthContextError("Impossible de décoder le jeton.") from exc

    if header.get("alg") != "HS256":
        raise AuthContextError("Algorithme de jeton non autorisé.")

    expected_sig = hmac.new(
        secret.encode("utf-8"), signing_input, hashlib.sha256
    ).digest()
    if not hmac.compare_digest(signature, expected_sig):
        raise AuthContextError("Signature de jeton invalide.")

    exp = payload.get("exp")
    if exp is not None and float(exp) < time.time():
        raise AuthContextError("Jeton expiré.")

    return payload


def resolve_actor_context(
    headers: Mapping[str, str],
    *,
    env_mode: EnvironmentMode | None = None,
    jwt_secret: str | None = None,
    allow_test_header_override: bool = False,
) -> AuthenticatedActor:
    """
    Résout l'acteur authentifié depuis les en-têtes HTTP.

    - En PROD / STAGING : X-Actor-Id est strictement interdit. Un Bearer token est requis.
    - En TEST / DEV : un repli explicite peut être utilisé uniquement si autorisé.
    """
    normalized_headers = {k.lower(): v for k, v in headers.items()}
    mode = env_mode or get_environment_mode()

    legacy_actor_header = normalized_headers.get("x-actor-id", "").strip()
    auth_header = normalized_headers.get("authorization", "").strip()

    if mode in (EnvironmentMode.PROD, EnvironmentMode.STAGING):
        if legacy_actor_header:
            raise AuthContextError(
                "X-Actor-Id est interdit en production/staging."
            )
        if not auth_header.lower().startswith("bearer "):
            raise AuthContextError("Jeton Bearer requis.")

        secret = (jwt_secret or os.getenv("AUTH_JWT_SECRET") or "").strip()
        if not secret:
            raise AuthContextError("AUTH_JWT_SECRET non configuré.")

        token = auth_header.split(" ", 1)[1].strip()
        claims = _verify_hs256_jwt(token, secret)

        sub = str(claims.get("sub") or claims.get("actor_id") or "").strip()
        org_raw = claims.get("organization_id") or claims.get("org_id")
        if not sub or not org_raw:
            raise AuthContextError("Claims sub/organization_id manquants dans le jeton.")

        org_id = _normalize_uuid(str(org_raw), "organization_id")
        raw_roles = claims.get("roles") or []
        if isinstance(raw_roles, str):
            roles = frozenset(r.strip().upper() for r in raw_roles.split(",") if r.strip())
        else:
            roles = frozenset(str(r).strip().upper() for r in raw_roles if str(r).strip())

        mfa_verified = bool(claims.get("mfa_verified") or claims.get("amr_mfa"))
        return AuthenticatedActor(
            actor_id=sub,
            organization_id=org_id,
            roles=roles,
            mfa_verified=mfa_verified,
            auth_method="bearer_hs256",
            claims=claims,
        )

    # Mode DEV / TEST : autorise X-Actor-Id uniquement si explicitement activé
    if auth_header.lower().startswith("bearer "):
        secret = (jwt_secret or os.getenv("AUTH_JWT_SECRET") or "").strip()
        if secret:
            token = auth_header.split(" ", 1)[1].strip()
            claims = _verify_hs256_jwt(token, secret)
            sub = str(claims.get("sub") or "").strip()
            org_id = _normalize_uuid(str(claims.get("organization_id") or ""), "organization_id")
            roles = frozenset(
                str(r).strip().upper() for r in (claims.get("roles") or []) if str(r).strip()
            )
            return AuthenticatedActor(
                actor_id=sub,
                organization_id=org_id,
                roles=roles,
                mfa_verified=bool(claims.get("mfa_verified")),
                auth_method="bearer_hs256",
                claims=claims,
            )

    if not allow_test_header_override and os.getenv("ALLOW_TEST_ACTOR_HEADER", "").lower() != "true":
        raise AuthContextError(
            "Authentification requise (override test non activé)."
        )

    if not legacy_actor_header:
        raise AuthContextError("Identifiant acteur absent en mode test.")

    org_header = normalized_headers.get("x-organization-id", "").strip()
    if not org_header:
        raise AuthContextError("X-Organization-Id requis en mode test.")
    org_id = _normalize_uuid(org_header, "X-Organization-Id")

    roles_header = normalized_headers.get("x-actor-roles", "OPERATEUR")
    roles = frozenset(
        r.strip().upper() for r in roles_header.split(",") if r.strip()
    )
    mfa_verified = normalized_headers.get("x-mfa-verified", "").lower() in ("1", "true", "yes")

    return AuthenticatedActor(
        actor_id=legacy_actor_header,
        organization_id=org_id,
        roles=roles,
        mfa_verified=mfa_verified,
        auth_method="test_header_override",
    )
