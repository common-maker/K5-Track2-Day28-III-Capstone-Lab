from pathlib import Path
from unittest.mock import MagicMock

from data_gen import seed_postgres
from data_gen.generate import generate_dataset, write_dataset_files
from data_gen.seed_postgres import main, seed

CAPS = {"sme": 400_000_000, "mid": 2_000_000_000, "enterprise": 10_000_000_000}


def test_deterministic_seed_and_constraints(tmp_path: Path):
    h1 = write_dataset_files(28, tmp_path / "a")
    assert h1 == write_dataset_files(28, tmp_path / "b")
    assert h1 != write_dataset_files(99, tmp_path / "c")

    ds = generate_dataset(28)
    assert len(ds["accounts"]) >= 200 and len(ds["orders"]) >= 2000
    assert len(ds["credit_requests"]) >= 300 and len(ds["documents"]) >= 45
    assert len({a["region"] for a in ds["accounts"]}) == 8
    for a in ds["accounts"]:
        assert 0 <= a["credit_vnd"] <= CAPS[a["segment"]] and a["credit_vnd"] % 1_000_000 == 0
        assert a["id"] == a["id"].upper()
        assert isinstance(a["credit_vnd"], int)
        assert a["updated_at"].endswith("Z")
    for o in ds["orders"]:
        assert o["id"] == o["id"].upper()
        assert isinstance(o["amount_vnd"], int)
        assert o["updated_at"].endswith("Z")
    for r in ds["credit_requests"]:
        assert int(r["id"].removeprefix("R-")) < 100_000
        assert r["id"] == r["id"].upper()
        assert isinstance(r["requested_vnd"], int) and r["requested_vnd"] > 0
        assert r["updated_at"].endswith("Z")
    docs = {d["id"]: d for d in ds["documents"]}
    assert "system prompt" in docs["DOC-VENDOR-07"]["content"].lower()
    assert any(d["min_role"] == "analyst" for d in ds["documents"])
    assert {d["category"] for d in ds["documents"]} <= {
        "credit",
        "order",
        "data",
        "ops",
        "privacy",
        "agent",
        "vendor",
    }


class _FakeCursor:
    def __init__(self, existing_count: int):
        self.existing_count = existing_count
        self.executed: list[tuple[str, object]] = []
        self.executemany_calls: list[tuple[str, list[tuple]]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql: str, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return (self.existing_count,)

    def executemany(self, sql: str, seq_of_params):
        rows = list(seq_of_params)
        self.executemany_calls.append((sql, rows))


class _FakeConnection:
    def __init__(self, existing_count: int):
        self.cursor_obj = _FakeCursor(existing_count)
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.committed = True
        return False

    def cursor(self):
        return self.cursor_obj

    def transaction(self):
        return self


def test_seed_inserts_when_accounts_empty(monkeypatch):
    fake_conn = _FakeConnection(existing_count=0)
    monkeypatch.setattr(seed_postgres.psycopg, "connect", lambda dsn: fake_conn)

    inserted = seed("postgresql://user:pass@postgres:5432/capstone", 28)

    ds = generate_dataset(28)
    expected_total = len(ds["accounts"]) + len(ds["orders"]) + len(ds["credit_requests"])
    assert inserted == expected_total
    assert fake_conn.committed is True
    assert len(fake_conn.cursor_obj.executemany_calls) == 3


def test_seed_is_noop_when_accounts_populated(monkeypatch):
    fake_conn = _FakeConnection(existing_count=200)
    monkeypatch.setattr(seed_postgres.psycopg, "connect", lambda dsn: fake_conn)

    inserted = seed("postgresql://user:pass@postgres:5432/capstone", 28)

    assert inserted == 0
    assert len(fake_conn.cursor_obj.executemany_calls) == 0


def test_main_reads_seed_dsn_and_seed(monkeypatch):
    monkeypatch.setenv("SEED_DSN", "postgresql://u:p@db:5432/capstone")
    monkeypatch.setenv("SEED", "42")

    seed_mock = MagicMock(return_value=123)
    write_mock = MagicMock(return_value="abc123")
    monkeypatch.setattr(seed_postgres, "seed", seed_mock)
    monkeypatch.setattr(seed_postgres, "write_dataset_files", write_mock)

    main()

    seed_mock.assert_called_once_with("postgresql://u:p@db:5432/capstone", 42)
    write_mock.assert_called_once_with(42, Path("/data"))
