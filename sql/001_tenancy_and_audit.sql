CREATE TABLE IF NOT EXISTS cabinets (
    id UUID PRIMARY KEY,
    nom TEXT NOT NULL,
    siren VARCHAR(9) NOT NULL UNIQUE,
    statut_compte TEXT NOT NULL,
    date_creation TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS organisations (
    id UUID PRIMARY KEY,
    siret VARCHAR(14) NOT NULL UNIQUE,
    raison_sociale TEXT NOT NULL,
    statut_abonnement TEXT NOT NULL,
    statut_dossier TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mandats_cabinet (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id),
    cabinet_id UUID NOT NULL REFERENCES cabinets(id),
    initiateur TEXT NOT NULL,
    niveau_acces TEXT NOT NULL,
    statut_mandat TEXT NOT NULL,
    date_creation TIMESTAMPTZ NOT NULL,
    date_activation TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS journal_audit (
    id UUID PRIMARY KEY,
    organization_id UUID,
    cabinet_id UUID,
    acteur_id UUID NOT NULL,
    action TEXT NOT NULL,
    cible_type TEXT NOT NULL,
    cible_id UUID NOT NULL,
    avant_etat JSONB,
    apres_etat JSONB,
    horodatage_utc TIMESTAMPTZ NOT NULL,
    hash_precedent TEXT NOT NULL,
    hash_chainage TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_journal_audit_org_date
    ON journal_audit (organization_id, horodatage_utc);

CREATE INDEX IF NOT EXISTS idx_journal_audit_hash_chainage
    ON journal_audit (hash_chainage);

CREATE OR REPLACE FUNCTION bloquer_mutation_audit()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'journal_audit est en append-only : % interdit', TG_OP;
END;
$$;

DROP TRIGGER IF EXISTS trg_journal_audit_no_update_delete ON journal_audit;
CREATE TRIGGER trg_journal_audit_no_update_delete
BEFORE UPDATE OR DELETE ON journal_audit
FOR EACH ROW
EXECUTE FUNCTION bloquer_mutation_audit();

DROP TRIGGER IF EXISTS trg_journal_audit_no_truncate ON journal_audit;
CREATE TRIGGER trg_journal_audit_no_truncate
BEFORE TRUNCATE ON journal_audit
FOR EACH STATEMENT
EXECUTE FUNCTION bloquer_mutation_audit();