-- Migration 010 : Role applicatif restreint app_rw (sans NOBYPASSRLS, journal_audit append-only)
-- Definir le mot de passe hors dépôt via : ALTER ROLE app_rw WITH PASSWORD '...';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_rw') THEN
        CREATE ROLE app_rw LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END $$;

GRANT USAGE, CREATE ON SCHEMA public TO app_rw;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_rw;

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    public.organisations,
    public.boites_mail_config,
    public.calculs_fiscaux_snapshots,
    public.documents_commerciaux,
    public.ecritures_comptables,
    public.factures_abonnement,
    public.lignes_ecriture_comptable,
    public.mails_ingerees_log,
    public.mandats_cabinet,
    public.mouvements_bancaires,
    public.periodes_comptables,
    public.pieces_justificatives,
    public.profils_entites_fiscaux,
    public.profils_tarifaires,
    public.tiers_commerciaux,
    public.webhooks_paiement
TO app_rw;

REVOKE UPDATE, DELETE ON TABLE public.journal_audit FROM app_rw;
GRANT SELECT, INSERT ON TABLE public.journal_audit TO app_rw;
