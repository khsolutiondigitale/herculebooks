import os
from pathlib import Path
import psycopg

env_path = Path(".env")
if env_path.exists():
    for line in env_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

sql = Path("sql/007_periodes_comptables.sql").read_text(encoding="utf-8")
with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
    with conn.cursor() as cur:
        cur.execute(sql)
        row = cur.execute(
            "SELECT to_regclass('public.periodes_comptables')"
        ).fetchone()
        print(row)
