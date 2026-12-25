import os
from pathlib import Path
import psycopg

env_path = Path(".env")
if env_path.exists():
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

sql = Path("sql/006_ecritures_comptables.sql").read_text(encoding="utf-8")
with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
    with conn.cursor() as cur:
        cur.execute(sql)
        cur.execute(
            "SELECT to_regclass('public.ecritures_comptables'), to_regclass('public.lignes_ecriture_comptable')"
        )
        print(cur.fetchone())
