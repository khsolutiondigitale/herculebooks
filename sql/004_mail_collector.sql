CREATE TABLE IF NOT EXISTS boites_mail_config (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    fournisseur VARCHAR(16) NOT NULL CHECK (fournisseur IN ('IMAP', 'GMAIL')),
    adresse_email VARCHAR(255) NOT NULL,
    hote_imap VARCHAR(255) NULL,
    port_imap INTEGER NOT NULL DEFAULT 993,
    dossier_imap VARCHAR(128) NOT NULL DEFAULT 'INBOX',
    secret_env_var VARCHAR(128) NOT NULL,
    actif BOOLEAN NOT NULL DEFAULT TRUE,
    dernier_uid_traite VARCHAR(128) NULL,
    derniere_synchro_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_boite_org_email UNIQUE (organization_id, adresse_email)
);

CREATE TABLE IF NOT EXISTS mails_ingerees_log (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    boite_id UUID NOT NULL REFERENCES boites_mail_config(id) ON DELETE CASCADE,
    message_id VARCHAR(255) NOT NULL,
    uid_imap VARCHAR(128) NULL,
    sujet VARCHAR(512) NULL,
    expediteur VARCHAR(255) NULL,
    nb_pieces_jointes INTEGER NOT NULL DEFAULT 0,
    statut VARCHAR(24) NOT NULL CHECK (statut IN ('TRAITE', 'IGNOREE_SANS_PJ', 'ERREUR')),
    erreur_detail TEXT NULL,
    traite_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_mail_boite_msgid UNIQUE (boite_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_mails_log_org
    ON mails_ingerees_log (organization_id, traite_at DESC);
