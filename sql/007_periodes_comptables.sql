CREATE TABLE IF NOT EXISTS periodes_comptables (
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    periode VARCHAR(7) NOT NULL, -- YYYY-MM
    statut VARCHAR(16) NOT NULL DEFAULT 'OUVERTE' CHECK (statut IN ('OUVERTE', 'CLOTUREE')),
    cloturee_par UUID,
    cloturee_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (organization_id, periode)
);

CREATE INDEX IF NOT EXISTS idx_periodes_org_statut
    ON periodes_comptables (organization_id, statut);
