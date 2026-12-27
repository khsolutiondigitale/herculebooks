-- ============================================================================
-- HERCULEbooks - 004_multi_tenant_core.sql
-- Socle multi-tenant PostgreSQL 16+ : organisations, packs pays, verrous,
-- barèmes millésimés, factures EN 16931 (BT-xxx), webhooks & audit append-only.
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ----------------------------------------------------------------------------
-- 1. Organisations, établissements & découplage profil fiscal / tarif SaaS
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS organizations (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    legal_name          TEXT NOT NULL,
    country_code        CHAR(2) NOT NULL,
    identifier_scheme   TEXT NOT NULL,               -- ex: FR:SIREN, BE:BCE
    identifier_value    TEXT NOT NULL,
    vat_id              TEXT,
    default_currency    CHAR(3) NOT NULL DEFAULT 'EUR',
    ui_locale           TEXT NOT NULL DEFAULT 'fr-FR',
    ai_locale           TEXT NOT NULL DEFAULT 'fr-FR',
    legal_locale        TEXT NOT NULL DEFAULT 'fr-FR',
    pricing_plan_code   TEXT NOT NULL,               -- protocole tarifaire SaaS (découplé du fiscal)
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (identifier_scheme, identifier_value)
);

CREATE TABLE IF NOT EXISTS establishments (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    code                TEXT NOT NULL,
    identifier_value    TEXT,                          -- ex: SIRET ou unité d'établissement
    label               TEXT,
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (organization_id, code)
);

-- ----------------------------------------------------------------------------
-- 2. Packs pays versionnés & profils fiscaux verrouillés / dérogations
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS country_packs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    country_code        CHAR(2) NOT NULL,
    pack_version        TEXT NOT NULL,
    effective_date      DATE NOT NULL,
    payload_json        JSONB NOT NULL,
    payload_hash        TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (country_code, pack_version)
);

CREATE TABLE IF NOT EXISTS fiscal_profiles (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    establishment_id    UUID REFERENCES establishments(id) ON DELETE SET NULL,
    country_pack_id     UUID NOT NULL REFERENCES country_packs(id),
    regime_code         TEXT NOT NULL,
    rule_version        TEXT NOT NULL,
    lock_state          TEXT NOT NULL CHECK (lock_state IN (
                            'DETECTE_AUTO',
                            'VERROUILLE_SNAPSHOT',
                            'VERROUILLE_AVEC_DEROGATION'
                        )),
    source              TEXT NOT NULL CHECK (source IN (
                            'API_REGISTRY',
                            'AI_SUGGESTION',
                            'EXPERT_OVERRIDE'
                        )),
    override_reason     TEXT,
    supporting_doc_hash TEXT,
    payload_hash        TEXT NOT NULL,
    locked_by           TEXT,
    locked_at           TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_derogation_requires_reason CHECK (
        lock_state <> 'VERROUILLE_AVEC_DEROGATION'
        OR (override_reason IS NOT NULL AND length(trim(override_reason)) > 0)
    )
);

-- ----------------------------------------------------------------------------
-- 3. Barèmes millésimés en base (TVA, IS/IR, cotisations sociales, aides)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tax_scales (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    country_code        CHAR(2) NOT NULL,
    scale_type          TEXT NOT NULL CHECK (scale_type IN (
                            'SOCIAL_COTISATIONS',
                            'IS_BAREME',
                            'IR_BAREME',
                            'AIDES_ALTERNANCE',
                            'TVA_REGIMES'
                        )),
    fiscal_year         SMALLINT NOT NULL,
    rule_version        TEXT NOT NULL,
    effective_from      DATE NOT NULL,
    effective_to        DATE,
    scale_json          JSONB NOT NULL,
    checksum_sha256     TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (country_code, scale_type, fiscal_year, rule_version)
);

-- ----------------------------------------------------------------------------
-- 4. Factures & lignes alignées EN 16931 (BT-xxx) + gouvernance IA / Visa
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS invoices (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    establishment_id    UUID REFERENCES establishments(id) ON DELETE SET NULL,
    direction           TEXT NOT NULL CHECK (direction IN ('OUTBOUND', 'INBOUND')),
    flow_type           TEXT NOT NULL CHECK (flow_type IN ('E_INVOICING', 'E_REPORTING')),
    bt_1_invoice_number TEXT NOT NULL,
    bt_2_issue_date     DATE NOT NULL,
    bt_3_type_code      TEXT NOT NULL,               -- ex: 380 facture, 381 avoir
    bt_5_currency_code  CHAR(3) NOT NULL DEFAULT 'EUR',
    bt_110_net_total    NUMERIC(14,2) NOT NULL,
    bt_112_tax_total    NUMERIC(14,2) NOT NULL,
    bt_115_gross_total  NUMERIC(14,2) NOT NULL,
    source_label_raw    TEXT,
    source_file_hash    TEXT NOT NULL,
    ai_model_version    TEXT,
    ai_prompt_version   TEXT,
    ai_rule_version     TEXT,
    ai_confidence       NUMERIC(5,4),
    review_status       TEXT NOT NULL CHECK (review_status IN (
                            'BROUILLON_IA',
                            'A_REVISER',
                            'PRE_VALIDE_AUTO',
                            'VALIDE_EXPERT',
                            'CONTRE_PASSE'
                        )),
    gateway_provider    TEXT NOT NULL DEFAULT 'grey_label_partner',
    gateway_status      TEXT NOT NULL DEFAULT 'DRAFT',
    external_doc_id     TEXT,
    parent_invoice_id   UUID REFERENCES invoices(id) ON DELETE RESTRICT,
    reversal_of_id      UUID REFERENCES invoices(id) ON DELETE RESTRICT,
    bank_reconciled_at  TIMESTAMPTZ,
    validated_by        TEXT,
    validated_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (organization_id, direction, bt_1_invoice_number),
    CONSTRAINT chk_expert_visa_metadata CHECK (
        review_status <> 'VALIDE_EXPERT'
        OR (validated_by IS NOT NULL AND validated_at IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS invoice_lines (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    invoice_id          UUID NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    bt_126_line_id      TEXT NOT NULL,
    bt_153_item_name    TEXT NOT NULL,
    bt_129_quantity     NUMERIC(14,4) NOT NULL,
    bt_146_unit_price   NUMERIC(14,4) NOT NULL,
    bt_131_line_net     NUMERIC(14,2) NOT NULL,
    en16931_tax_cat     TEXT NOT NULL,               -- S, Z, E, AE, K, G, O
    local_tax_code      TEXT NOT NULL,
    tax_rate            NUMERIC(6,3) NOT NULL,
    pivot_account_code  TEXT NOT NULL,
    local_account_code  TEXT NOT NULL,
    analytical_code     TEXT,
    UNIQUE (invoice_id, bt_126_line_id)
);

-- ----------------------------------------------------------------------------
-- 5. Webhooks idempotents (Marque Grise) & journal d'audit append-only
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gateway_webhook_events (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    event_id            TEXT NOT NULL,
    event_type          TEXT NOT NULL,
    payload_json        JSONB NOT NULL,
    payload_hash        TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN (
                            'PENDING', 'PROCESSED', 'DUPLICATE_IGNORED', 'FAILED'
                        )),
    error_detail        TEXT,
    received_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at        TIMESTAMPTZ,
    UNIQUE (organization_id, event_id)
);

CREATE TABLE IF NOT EXISTS audit_journal (
    id                  BIGSERIAL PRIMARY KEY,
    organization_id     UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    entity_type         TEXT NOT NULL,
    entity_id           TEXT NOT NULL,
    action              TEXT NOT NULL,
    actor_type          TEXT NOT NULL CHECK (actor_type IN ('AI', 'USER', 'EXPERT', 'SYSTEM')),
    actor_id            TEXT NOT NULL,
    rule_version        TEXT,
    payload_hash        TEXT NOT NULL,
    prev_entry_hash     TEXT,
    entry_hash          TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Protection anti-modification / anti-suppression sur le journal d'audit
CREATE OR REPLACE FUNCTION prevent_audit_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_journal is append-only: % is forbidden', TG_OP;
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_no_update ON audit_journal;
CREATE TRIGGER trg_audit_no_update
    BEFORE UPDATE OR DELETE ON audit_journal
    FOR EACH ROW EXECUTE FUNCTION prevent_audit_mutation();

-- ----------------------------------------------------------------------------
-- 6. Index & Row-Level Security (RLS) multi-tenant
-- ----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_establishments_org ON establishments (organization_id);
CREATE INDEX IF NOT EXISTS idx_fiscal_profiles_org ON fiscal_profiles (organization_id, lock_state);
CREATE INDEX IF NOT EXISTS idx_tax_scales_lookup ON tax_scales (country_code, scale_type, fiscal_year, effective_from);
CREATE INDEX IF NOT EXISTS idx_invoices_org_status ON invoices (organization_id, review_status, bt_2_issue_date);
CREATE INDEX IF NOT EXISTS idx_invoices_gateway_ext ON invoices (organization_id, external_doc_id);
CREATE INDEX IF NOT EXISTS idx_invoice_lines_invoice ON invoice_lines (invoice_id);
CREATE INDEX IF NOT EXISTS idx_webhooks_org_type ON gateway_webhook_events (organization_id, event_type, received_at);
CREATE INDEX IF NOT EXISTS idx_audit_org_entity ON audit_journal (organization_id, entity_type, entity_id, id);

ALTER TABLE establishments ENABLE ROW LEVEL SECURITY;
ALTER TABLE fiscal_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE invoices ENABLE ROW LEVEL SECURITY;
ALTER TABLE invoice_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE gateway_webhook_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_journal ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_establishments ON establishments;
CREATE POLICY tenant_isolation_establishments ON establishments
    USING (organization_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS tenant_isolation_fiscal_profiles ON fiscal_profiles;
CREATE POLICY tenant_isolation_fiscal_profiles ON fiscal_profiles
    USING (organization_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS tenant_isolation_invoices ON invoices;
CREATE POLICY tenant_isolation_invoices ON invoices
    USING (organization_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS tenant_isolation_invoice_lines ON invoice_lines;
CREATE POLICY tenant_isolation_invoice_lines ON invoice_lines
    USING (organization_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS tenant_isolation_webhooks ON gateway_webhook_events;
CREATE POLICY tenant_isolation_webhooks ON gateway_webhook_events
    USING (organization_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS tenant_isolation_audit ON audit_journal;
CREATE POLICY tenant_isolation_audit ON audit_journal
    USING (organization_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
