CREATE TABLE IF NOT EXISTS ecritures_comptables (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    journal_code VARCHAR(8) NOT NULL CHECK (journal_code IN ('AC', 'VE', 'BQ', 'OD')),
    periode VARCHAR(7) NOT NULL, -- YYYY-MM
    date_ecriture DATE NOT NULL,
    libelle VARCHAR(255) NOT NULL,
    piece_ref VARCHAR(128),
    statut VARCHAR(16) NOT NULL DEFAULT 'BROUILLARD' CHECK (statut IN ('BROUILLARD', 'VALIDEE')),
    total_debit NUMERIC(14, 2) NOT NULL CHECK (total_debit >= 0),
    total_credit NUMERIC(14, 2) NOT NULL CHECK (total_credit >= 0),
    created_by UUID NOT NULL,
    validated_by UUID,
    validated_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_ecriture_equilibree CHECK (total_debit = total_credit)
);

CREATE TABLE IF NOT EXISTS lignes_ecriture_comptable (
    id UUID PRIMARY KEY,
    ecriture_id UUID NOT NULL REFERENCES ecritures_comptables(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    compte_pcg VARCHAR(16) NOT NULL,
    libelle_ligne VARCHAR(255),
    debit NUMERIC(14, 2) NOT NULL DEFAULT 0 CHECK (debit >= 0),
    credit NUMERIC(14, 2) NOT NULL DEFAULT 0 CHECK (credit >= 0),
    CONSTRAINT chk_ligne_sens_unique CHECK (
        (debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0)
    )
);

CREATE INDEX IF NOT EXISTS idx_ecritures_org_periode
    ON ecritures_comptables (organization_id, periode, date_ecriture);

CREATE INDEX IF NOT EXISTS idx_lignes_ecriture
    ON lignes_ecriture_comptable (ecriture_id);