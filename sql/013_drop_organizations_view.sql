-- ============================================================================
-- HERCULEbooks - 013_drop_organizations_view.sql
-- Suppression de la vue de compatibilite organizations.
-- Raison : vue proprietaire postgres sans security_invoker,
-- elle contournait la RLS forcee de organisations.
-- Aucun code applicatif ne l'utilise (verifie le 31/12/2026).
-- ============================================================================

DROP VIEW IF EXISTS public.organizations;