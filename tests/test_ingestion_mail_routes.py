from contextlib import nullcontext
from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.engines_routes import build_engines_router


class _FakeCursor:
    def __init__(self, row=None, calls=None):
        self._row = row
        self._calls = calls if calls is not None else []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self._calls.append((sql, params))
        return None

    def fetchone(self):
        return self._row


class _FakeTx:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    autocommit = False

    def __init__(self, boite_row=None):
        self.boite_row = boite_row
        self.calls = []

    def cursor(self):
        return _FakeCursor(self.boite_row, self.calls)

    def transaction(self):
        return _FakeTx()

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return self

    def fetchone(self):
        return self.boite_row


class _FakePipeline:
    def __init__(self, conn, moteur_compta=None, stockage_dir=None):
        self.conn = conn
        self.moteur_compta = moteur_compta
        self.stockage_dir = stockage_dir

    def ingerere_piece(self, **kwargs):
        return {"statut": "OK", "sha256_hash": kwargs.get("sha256_hash", "fake_sha256"), "org": str(kwargs["organization_id"])}


class _FakeCollector:
    def __init__(self, conn, pipeline=None, client_mail=None):
        self.conn = conn

    def synchroniser_boite(self, **kwargs):
        return {"boite_id": str(kwargs["boite_id"]), "importes": 1, "doublons": 0}


def test_ingestion_et_mail_routes_rls_context(monkeypatch, tmp_path):
    import app.api.engines_routes as mod

    monkeypatch.setattr(mod, "PipelineIngestionIA", _FakePipeline)
    monkeypatch.setattr(mod, "CollecteurMailIngestion", _FakeCollector)

    org_id = uuid4()
    boite_id = uuid4()
    boite_row = (boite_id, org_id, "IMAP", "compta@test.local", "imap.test.local", 993, True, "INBOX", "IMAP_SECRET", None)

    app = FastAPI()
    conn = _FakeConn(boite_row=boite_row)
    app.include_router(
        build_engines_router(
            tenant_conn_provider=lambda org_id: nullcontext(conn),
            ledger_provider=lambda c: object(),
                org_exists_provider=lambda oid: True,
            ingestion_stockage_dir=tmp_path,
        )
    )
    client = TestClient(app)
    headers = {"X-Organization-Id": str(org_id)}

    r1 = client.post(
        f"/organisations/{org_id}/ingestion/pieces",
        headers=headers,
        json={
            "acteur_id": str(uuid4()),
            "source_type": "SCAN_PDF",
            "nom_fichier": "facture.pdf",
            "mime_type": "application/pdf",
            "contenu_base64": "YWJj",
            "periode_cible": "2026-12",
        },
    )
    assert r1.status_code in (200, 201)

    r2 = client.post(
        f"/organisations/{org_id}/mail/boites/{boite_id}/synchroniser",
        headers=headers,
        json={"acteur_id": str(uuid4()), "periode_cible": "2026-12"},
    )
    assert r2.status_code in (200, 201)
    assert any("set_config" in sql for sql, _ in conn.calls)
