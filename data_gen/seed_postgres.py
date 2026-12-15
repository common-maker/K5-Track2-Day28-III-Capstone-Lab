from __future__ import annotations

import os
from pathlib import Path
import psycopg

from data_gen.generate import generate_dataset, write_dataset_files


def seed(dsn: str, seed: int = 28) -> int:
    """Seed Postgres CRM/ERP tables in a single transaction; no-op if crm.accounts is populated."""
    ds = generate_dataset(seed)
    with psycopg.connect(dsn) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM crm.accounts")
                row = cur.fetchone()
                if row and row[0] > 0:
                    return 0

                cur.executemany(
                    """
                    INSERT INTO crm.accounts (
                        id, display_name, region, segment, status, credit_vnd, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            a["id"],
                            a["display_name"],
                            a["region"],
                            a["segment"],
                            a["status"],
                            a["credit_vnd"],
                            a["updated_at"],
                        )
                        for a in ds["accounts"]
                    ],
                )
                cur.executemany(
                    """
                    INSERT INTO erp.orders (
                        id, account_id, amount_vnd, status, updated_at
                    ) VALUES (%s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            o["id"],
                            o["account_id"],
                            o["amount_vnd"],
                            o["status"],
                            o["updated_at"],
                        )
                        for o in ds["orders"]
                    ],
                )
                cur.executemany(
                    """
                    INSERT INTO erp.credit_requests (
                        id, account_id, requested_vnd, reason, status, idempotency_key, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            r["id"],
                            r["account_id"],
                            r["requested_vnd"],
                            r["reason"],
                            r["status"],
                            r["idempotency_key"],
                            r["updated_at"],
                        )
                        for r in ds["credit_requests"]
                    ],
                )

    return len(ds["accounts"]) + len(ds["orders"]) + len(ds["credit_requests"])


def main() -> None:
    """CLI entrypoint reading SEED_DSN and SEED, seeding Postgres, and writing /data/docs."""
    dsn = os.environ["SEED_DSN"]
    seed_val = int(os.environ.get("SEED", "28"))
    seed(dsn, seed_val)
    write_dataset_files(seed_val, Path("/data"))


if __name__ == "__main__":
    main()
