-- ============================================================================
-- HERCULEbooks - 003_ingestion_ia.sql (corrigé / harmonisé 004)
-- Ingestion des pièces justificatives (OCR, scan, mail, CRM), isolation RLS
-- multi-tenant et passerelle vers la gouvernance EN 16931 / invoices.
-- ============================================================================

CREATE TABLE IF NOT EXISTS pieces_justificatives (
    id                      UUID PRIMARY KEY,
    organization_id         UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    establishment_id        UUID NULL REFERENCES establishments(id) ON DELETE SET NULL,
    source_type             VARCHAR(24) NOT NULL CHECK (
                                source_type IN ('UPLOAD_PHOTO', 'SCAN_PDF', 'MAIL_IMAP', 'MAIL_GMAIL', 'CRM_DOC')
                            ),
    source_ref              VARCHAR(255) NULL,
    nom_fichier             VARCHAR(255) NOT NULL,
    mime_type               VARCHAR(128) NOT NULL,
    taille_octets           INTEGER NOT NULL CHECK (taille_octets >= 0),
    sha256_hash             VARCHAR(64) NOT NULL,
    stockage_chemin         VARCHAR(512) NOT NULL,
    statut_traitement       VARCHAR(32) NOT NULL CHECK (
                                statut_traitement IN (
                                    'RECUE',
                                    'DOUBLON_IGNORE',
                                    'BROUILLON_IA',
                                    'A_REVISER',
                                    'PRE_VALIDE_AUTO',
                                    'VALIDE_EXPERT',
                                    'REJETEE',
                                    'CONTRE_PASSE'
                                )
                            ),
    type_document_ia        VARCHAR(24) NULL CHECK (
                                type_document_ia IN ('FACTURE_ACHAT', 'FACTURE_VENTE', 'AVOIR', 'TICKET', 'BON_COMMANDE', 'INCONNU')
                            ),
    fournisseur_nom         VARCHAR(255) NULL,
    fournisseur_siret       VARCHAR(14) NULL,
    fournisseur_identifiant VARCHAR(64) NULL, -- BCE/KBO, TVA intracommunautaire, etc.
    pays_code               CHAR(2) NULL,
    date_document           DATE NULL,
    periode_cible           VARCHAR(7) NULL,
    montant_ht              NUMERIC(14, 2) NULL,
    montant_tva             NUMERIC(14, 2) NULL,
    montant_ttc             NUMERIC(14, 2) NULL,
    devise                  VARCHAR(8) NOT NULL DEFAULT 'EUR',
    journal_suggere         VARCHAR(8) NULL,
    compte_charge_pcg       VARCHAR(16) NULL,
    compte_tva_pcg          VARCHAR(16) NULL,
    compte_tiers_pcg        VARCHAR(16) NULL,
    confiance_ia            NUMERIC(5, 4) NOT NULL DEFAULT 0.0000 CHECK (confiance_ia >= 0 AND confiance_ia <= 1),
    anomalies_json          JSONB NOT NULL DEFAULT '[]'::jsonb,
    extraction_brute_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    ecriture_brouillard_id   UUID NULL,
    invoice_id              UUID NULL REFERENCES invoices(id) ON DELETE SET NULL,
    created_by              UUID NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_piece_org_sha256 UNIQUE (organization_id, sha256_hash)
);

CREATE INDEX IF NOT EXISTS idx_pieces_org_statut
    ON pieces_justificatives (organization_id, statut_traitement, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_pieces_org_invoice
    ON pieces_justificatives (organization_id, invoice_id);

ALTER TABLE pieces_justificatives ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_pieces_justificatives ON pieces_justificatives;
CREATE POLICY tenant_isolation_pieces_justificatives ON pieces_justificatives
    USING (organization_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
