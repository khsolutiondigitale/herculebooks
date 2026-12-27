from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Mapping

from app.db.session import DatabaseConfigError, get_database_url, tenant_db_transaction

DEFAULT_SCALE_TYPES: tuple[str, ...] = (
    "SOCIAL_COTISATIONS",
    "IS_BAREME",
    "IR_BAREME",
    "AIDES_ALTERNANCE",
)


class ScaleNotFoundError(LookupError):
    """Levée lorsqu'un barème millésimé est introuvable."""


class ScaleChecksumError(ValueError):
    """Levée lorsque l'empreinte SHA-256 du barème ne correspond pas au contenu."""


@dataclass(frozen=True)
class TaxScaleRecord:
    """Représentation typée d'un barème millésimé chargé depuis tax_scales."""

    country_code: str
    scale_type: str
    fiscal_year: int
    rule_version: str
    effective_from: date
    effective_to: date | None
    scale_data: dict[str, Any]
    checksum_sha256: str
    source: str = "POSTGRES_TAX_SCALES"


def compute_scale_checksum(scale_payload: Mapping[str, Any]) -> str:
    """Calcule un SHA-256 canonique sur le JSON d'un barème."""
    canonical = json.dumps(scale_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class TaxScalesRepository:
    """Accès aux barèmes millésimés (PostgreSQL tax_scales + repli local de test)."""

    def __init__(
        self,
        *,
        fallback_scales: Mapping[tuple[str, str, int], TaxScaleRecord] | None = None,
        allow_fallback_when_unconfigured: bool = True,
        connection_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._fallback_scales: dict[tuple[str, str, int], TaxScaleRecord] = dict(fallback_scales or {})
        self._allow_fallback_when_unconfigured = allow_fallback_when_unconfigured
        self._connection_factory = connection_factory

    def register_fallback_scale(self, record: TaxScaleRecord) -> None:
        """Enregistre un barème de repli (utile pour les tests hors base)."""
        key = (record.country_code.upper(), record.scale_type.upper(), int(record.fiscal_year))
        self._fallback_scales[key] = record

    def get_scale(
        self,
        *,
        organization_id: str,
        country_code: str,
        scale_type: str,
        fiscal_year: int,
        as_of_date: date | None = None,
        rule_version: str | None = None,
        verify_checksum: bool = True,
        prefer_fallback: bool = False,
    ) -> TaxScaleRecord:
        """
        Charge un barème depuis PostgreSQL (tax_scales), avec repli optionnel
        si aucune base n'est configurée ou si prefer_fallback=True.
        """
        country = country_code.strip().upper()
        kind = scale_type.strip().upper()
        year = int(fiscal_year)
        ref_date = as_of_date or date.today()

        dsn = get_database_url()
        if not prefer_fallback and (dsn or self._connection_factory is not None):
            record = self._fetch_from_postgres(
                organization_id=organization_id,
                country_code=country,
                scale_type=kind,
                fiscal_year=year,
                as_of_date=ref_date,
                rule_version=rule_version,
                dsn=dsn,
            )
            if verify_checksum:
                self._verify_checksum(record)
            return record

        if not self._allow_fallback_when_unconfigured and not prefer_fallback:
            raise DatabaseConfigError(
                "DATABASE_URL non configurée et repli local désactivé."
            )

        key = (country, kind, year)
        fallback = self._fallback_scales.get(key)
        if fallback is None:
            raise ScaleNotFoundError(
                f"Barème introuvable (repli): {country}/{kind}/{year}"
            )
        if verify_checksum:
            self._verify_checksum(fallback)
        return fallback

    def get_all_four_scales(
        self,
        *,
        organization_id: str,
        country_code: str,
        fiscal_year: int,
        as_of_date: date | None = None,
        verify_checksum: bool = True,
        prefer_fallback: bool = False,
    ) -> dict[str, TaxScaleRecord]:
        """Charge les 4 barèmes socles (SOCIAL_COTISATIONS, IS, IR, AIDES)."""
        scales: dict[str, TaxScaleRecord] = {}
        for scale_type in DEFAULT_SCALE_TYPES:
            scales[scale_type] = self.get_scale(
                organization_id=organization_id,
                country_code=country_code,
                scale_type=scale_type,
                fiscal_year=fiscal_year,
                as_of_date=as_of_date,
                verify_checksum=verify_checksum,
                prefer_fallback=prefer_fallback,
            )
        return scales

    def _fetch_from_postgres(
        self,
        *,
        organization_id: str,
        country_code: str,
        scale_type: str,
        fiscal_year: int,
        as_of_date: date,
        rule_version: str | None,
        dsn: str | None,
    ) -> TaxScaleRecord:
        query = """
            SELECT
                country_code,
                scale_type,
                fiscal_year,
                rule_version,
                effective_from,
                effective_to,
                scale_json,
                checksum_sha256
            FROM tax_scales
            WHERE country_code = %s
              AND scale_type = %s
              AND fiscal_year = %s
              AND effective_from <= %s
              AND (effective_to IS NULL OR effective_to >= %s)
              AND (%s IS NULL OR rule_version = %s)
            ORDER BY effective_from DESC, created_at DESC
            LIMIT 1
        """
        params = (
            country_code,
            scale_type,
            fiscal_year,
            as_of_date,
            as_of_date,
            rule_version,
            rule_version,
        )

        tx_ctx = (
            self._connection_factory(organization_id=organization_id)
            if self._connection_factory is not None
            else tenant_db_transaction(organization_id, dsn=dsn)
        )

        with tx_ctx as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                row = cur.fetchone()

        if row is None:
            raise ScaleNotFoundError(
                f"Barème introuvable dans tax_scales: {country_code}/{scale_type}/{fiscal_year}"
            )

        raw_json = row[6]
        scale_data = json.loads(raw_json) if isinstance(raw_json, str) else dict(raw_json)

        return TaxScaleRecord(
            country_code=str(row[0]),
            scale_type=str(row[1]),
            fiscal_year=int(row[2]),
            rule_version=str(row[3]),
            effective_from=row[4],
            effective_to=row[5],
            scale_data=scale_data,
            checksum_sha256=str(row[7]),
            source="POSTGRES_TAX_SCALES",
        )

    @staticmethod
    def _verify_checksum(record: TaxScaleRecord) -> None:
        expected = compute_scale_checksum(record.scale_data)
        if record.checksum_sha256 and record.checksum_sha256.lower() != expected.lower():
            raise ScaleChecksumError(
                f"Checksum invalide pour {record.country_code}/{record.scale_type}/{record.fiscal_year}"
            )
