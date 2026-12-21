"""core.db: Supabase REST client, Postgres pool and the fetch/execute adapter (no real DB)."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from research_desk.core import db
from research_desk.core.settings import MissingSetting


def test_supabase_client_uses_the_service_key(monkeypatch):
    calls = []
    client = object()

    def fake_create_client(url, key):
        calls.append((url, key))
        return client

    monkeypatch.setattr(db, "create_client", fake_create_client)
    assert db.supabase_client("https://x.supabase.co", "service-key") is client
    assert calls == [("https://x.supabase.co", "service-key")]


@pytest.fixture
def fake_create_pool(monkeypatch):
    pool = MagicMock(name="pool")
    create = AsyncMock(return_value=pool)
    monkeypatch.setattr(db.asyncpg, "create_pool", create)
    return create


async def test_pool_settings(fake_create_pool, monkeypatch):
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://user@host:6543/postgres")

    pool = await db.create_pool(max_size=10)

    assert pool is fake_create_pool.return_value
    fake_create_pool.assert_awaited_once_with(
        "postgresql://user@host:6543/postgres",
        min_size=1, max_size=10, statement_cache_size=0,
    )


async def test_pool_explicit_url_wins(fake_create_pool, monkeypatch):
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://from-env")
    await db.create_pool("postgresql://explicit", max_size=3)
    assert fake_create_pool.await_args.args == ("postgresql://explicit",)
    assert fake_create_pool.await_args.kwargs["max_size"] == 3


@pytest.mark.parametrize("value", [None, ""])
async def test_pool_requires_db_url(fake_create_pool, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    else:
        monkeypatch.setenv("SUPABASE_DB_URL", value)

    with pytest.raises(MissingSetting) as exc:
        await db.create_pool(max_size=10)
    assert str(exc.value) == "SUPABASE_DB_URL is required"
    assert isinstance(exc.value, RuntimeError)
    fake_create_pool.assert_not_awaited()

    with pytest.raises(MissingSetting, match="^SUPABASE_DB_URL is required$"):
        await db.SupabaseSQL.from_env(max_size=10)


class FakeRecord(Mapping):
    """Stands in for asyncpg.Record: a mapping, but not a dict."""

    def __init__(self, **values):
        self._values = values

    def __getitem__(self, key):
        return self._values[key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)


class FakeTransaction:
    """Stands in for asyncpg's Transaction: start / commit / rollback land in the conn's calls."""

    def __init__(self, conn):
        self.conn = conn

    async def start(self):
        self.conn.calls.append(("begin",))

    async def commit(self):
        self.conn.calls.append(("commit",))

    async def rollback(self):
        self.conn.calls.append(("rollback",))


class FakeConn:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def fetch(self, sql, *args):
        self.calls.append(("fetch", sql, args))
        return self.rows

    async def execute(self, sql, *args):
        self.calls.append(("execute", sql, args))
        return "UPDATE 1"

    def transaction(self):
        return FakeTransaction(self)


class FakePool:
    def __init__(self, conn):
        self.conn = conn
        self.close = AsyncMock()
        self.acquired = 0
        self.released = 0

    def acquire(self):
        conn = self.conn
        pool = self

        class _Acquire:
            async def __aenter__(self):
                pool.acquired += 1
                return conn

            async def __aexit__(self, *exc):
                pool.released += 1
                return False

        return _Acquire()


async def test_fetch_returns_plain_dicts_and_passes_args_positionally():
    conn = FakeConn([FakeRecord(id=1, title="a"), FakeRecord(id=2, title="b")])
    sql = db.SupabaseSQL(FakePool(conn))

    rows = await sql.fetch("SELECT id, title FROM t WHERE id = ANY($1) AND w = $2", [[1, 2], "w"])

    assert rows == [{"id": 1, "title": "a"}, {"id": 2, "title": "b"}]
    assert all(type(row) is dict for row in rows)
    assert conn.calls == [("fetch", "SELECT id, title FROM t WHERE id = ANY($1) AND w = $2",
                           ([1, 2], "w"))]


async def test_fetch_without_args_and_execute_and_close():
    conn = FakeConn([])
    pool = FakePool(conn)
    sql = db.SupabaseSQL(pool)

    assert await sql.fetch("SELECT 1") == []
    assert await sql.execute("UPDATE t SET x=$1 WHERE id=$2", (5, 7)) is None
    await sql.close()

    assert conn.calls == [("fetch", "SELECT 1", ()),
                          ("execute", "UPDATE t SET x=$1 WHERE id=$2", (5, 7))]
    pool.close.assert_awaited_once()


async def test_from_env_builds_the_adapter_on_a_new_pool(monkeypatch):
    conn = FakeConn([FakeRecord(n=1)])
    create = AsyncMock(return_value=FakePool(conn))
    monkeypatch.setattr(db.asyncpg, "create_pool", create)
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://from-env")

    sql = await db.SupabaseSQL.from_env(max_size=10)

    assert await sql.fetch("SELECT 1 AS n") == [{"n": 1}]
    create.assert_awaited_once_with("postgresql://from-env", min_size=1, max_size=10,
                                    statement_cache_size=0)


# ── one transaction on one connection ────────────────────────────────────────

async def test_transaction_runs_every_statement_on_one_connection_then_commits():
    conn = FakeConn([FakeRecord(id=7)])
    pool = FakePool(conn)
    sql = db.SupabaseSQL(pool)

    async with sql.transaction() as tx:
        rows = await tx.fetch("SELECT id FROM t WHERE id = ANY($1) FOR UPDATE", [[7]])
        assert await tx.execute("UPDATE t SET x=$1 WHERE id=$2", (5, 7)) is None
        assert conn.calls[-1][0] == "execute"   # nothing committed inside the block

    assert rows == [{"id": 7}]
    assert all(type(row) is dict for row in rows)
    assert conn.calls == [
        ("begin",),
        ("fetch", "SELECT id FROM t WHERE id = ANY($1) FOR UPDATE", ([7],)),
        ("execute", "UPDATE t SET x=$1 WHERE id=$2", (5, 7)),
        ("commit",),
    ]
    assert (pool.acquired, pool.released) == (1, 1)


async def test_transaction_rolls_back_and_reraises_when_the_block_raises():
    conn = FakeConn([FakeRecord(id=7)])
    pool = FakePool(conn)
    sql = db.SupabaseSQL(pool)

    class CountMismatch(Exception):
        pass

    with pytest.raises(CountMismatch):
        async with sql.transaction() as tx:
            await tx.execute("UPDATE t SET x=1")
            raise CountMismatch("1 row changed, 2 expected")

    assert conn.calls == [("begin",), ("execute", "UPDATE t SET x=1", ()), ("rollback",)]
    assert (pool.acquired, pool.released) == (1, 1)


async def test_transaction_rolls_back_when_a_statement_fails():
    class FailingConn(FakeConn):
        async def execute(self, sql, *args):
            self.calls.append(("execute", sql, args))
            raise RuntimeError("deadlock detected")

    conn = FailingConn([])
    sql = db.SupabaseSQL(FakePool(conn))

    with pytest.raises(RuntimeError, match="deadlock detected"):
        async with sql.transaction() as tx:
            await tx.execute("UPDATE t SET x=1")

    assert conn.calls[-1] == ("rollback",)
    assert ("commit",) not in conn.calls


async def test_transaction_rolls_back_when_cancelled():
    """Ctrl+C / task cancellation is not an Exception; it must not commit either."""
    conn = FakeConn([])
    sql = db.SupabaseSQL(FakePool(conn))

    with pytest.raises(asyncio.CancelledError):
        async with sql.transaction():
            raise asyncio.CancelledError()

    assert conn.calls == [("begin",), ("rollback",)]


async def test_fetch_and_execute_still_take_their_own_connection():
    conn = FakeConn([])
    pool = FakePool(conn)
    sql = db.SupabaseSQL(pool)

    await sql.fetch("SELECT 1")
    await sql.execute("SELECT 2")

    assert (pool.acquired, pool.released) == (2, 2)
    assert ("begin",) not in conn.calls


# ── reachability checks for doctor (no table, no row) ───────────────────────

SERVICE_KEY = "service-key-do-not-print-0001"
DB_PASSWORD = "db-password-do-not-print-0002"
DB_URL = f"postgresql://postgres.ref:{DB_PASSWORD}@db.example.invalid:6543/postgres"


OPENAPI = {"content-type": "application/openapi+json; charset=utf-8"}   # what PostgREST's root sends


def test_rest_status_gets_the_rest_root_with_the_service_key():
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(200, headers=OPENAPI, text="{}")

    status = db.rest_status("https://x.supabase.co/", SERVICE_KEY, transport=httpx.MockTransport(answer))
    assert status == 200
    (request,) = seen
    assert request.method == "GET"
    assert str(request.url) == "https://x.supabase.co/rest/v1/"
    assert request.headers["apikey"] == SERVICE_KEY
    assert request.headers["authorization"] == f"Bearer {SERVICE_KEY}"


@pytest.mark.parametrize("code", [401, 403, 404, 503])
def test_rest_status_returns_any_answer_as_it_is(code):
    transport = httpx.MockTransport(lambda request: httpx.Response(code))
    assert db.rest_status("https://x.supabase.co", SERVICE_KEY, transport=transport) == code


def test_rest_status_follows_no_redirect():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(302, headers={"Location": "https://elsewhere.example/"}))
    assert db.rest_status("https://x.supabase.co", SERVICE_KEY, transport=transport) == 302


def test_rest_status_without_an_answer_names_only_the_error_class():
    def answer(request):
        raise httpx.ConnectTimeout(f"no answer from {request.url} for {SERVICE_KEY}")

    with pytest.raises(db.DBUnreachable) as exc:
        db.rest_status("https://ref.supabase.co", SERVICE_KEY, transport=httpx.MockTransport(answer))
    assert str(exc.value) == "ConnectTimeout"
    assert exc.value.__cause__ is None and exc.value.__suppress_context__


def test_rest_status_has_a_time_limit(monkeypatch):
    made = []
    real_client = httpx.Client

    def client(**kwargs):
        made.append(kwargs)
        return real_client(**kwargs)

    monkeypatch.setattr(db.httpx, "Client", client)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, headers=OPENAPI))
    db.rest_status("https://x.supabase.co", SERVICE_KEY, transport=transport)
    db.rest_status("https://x.supabase.co", SERVICE_KEY, timeout=2, transport=transport)
    assert [kwargs["timeout"] for kwargs in made] == [db.REST_CHECK_TIMEOUT_S, 2]
    assert db.REST_CHECK_TIMEOUT_S == 5.0


@pytest.mark.parametrize("url", ["http://x.supabase.co", "HTTP://x.supabase.co/", "ftp://x.supabase.co",
                                 "x.supabase.co", "//x.supabase.co", "http://127.0.0.2:54321",
                                 "http://localhost.x.supabase.co", "http://127.0.0.1.x.supabase.co"])
def test_rest_status_sends_no_key_to_an_address_that_is_not_https(url):
    """A key over plain http would cross the network readable: refused before any header is sent."""
    seen = []
    transport = httpx.MockTransport(lambda request: seen.append(request) or httpx.Response(200, json={}))
    with pytest.raises(db.DBUnreachable) as exc:
        db.rest_status(url, SERVICE_KEY, transport=transport)
    assert str(exc.value) == db.REST_NOT_HTTPS
    assert "SUPABASE_URL" in str(exc.value)
    assert "supabase.co" not in str(exc.value) and SERVICE_KEY not in str(exc.value)
    assert exc.value.__cause__ is None and seen == []


def test_rest_status_sends_nothing_to_an_address_it_cannot_read():
    seen = []
    transport = httpx.MockTransport(lambda request: seen.append(request) or httpx.Response(200, json={}))
    with pytest.raises(db.DBUnreachable) as exc:
        db.rest_status("https://[x.supabase.co", SERVICE_KEY, transport=transport)
    assert str(exc.value) == "ValueError" and seen == []


@pytest.mark.parametrize("url", ["https://x.supabase.co", "HTTPS://x.supabase.co/",
                                 "http://127.0.0.1:54321", "http://localhost:54321/", "http://LOCALHOST"])
def test_rest_status_sends_to_https_or_to_this_pc(url):
    seen = []
    transport = httpx.MockTransport(lambda request: seen.append(request) or httpx.Response(200, json={}))
    assert db.rest_status(url, SERVICE_KEY, transport=transport) == 200
    assert len(seen) == 1


@pytest.mark.parametrize("content_type", ["application/openapi+json; charset=utf-8", "application/json",
                                          "Application/JSON;charset=utf-8"])
def test_a_200_in_json_is_the_rest_roots_answer(content_type):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, headers={"content-type": content_type}))
    assert db.rest_status("https://x.supabase.co", SERVICE_KEY, transport=transport) == 200


@pytest.mark.parametrize("content_type", [None, "text/html; charset=utf-8", "text/plain", "application/jsonp"])
def test_a_200_that_is_not_json_is_not_the_rest_root(content_type):
    """A mistyped address (a web page, a proxy's sign-in page) also answers 200."""
    headers = {} if content_type is None else {"content-type": content_type}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, text="<html></html>"))
    with pytest.raises(db.DBUnreachable) as exc:
        db.rest_status("https://x.supabase.co", SERVICE_KEY, transport=transport)
    assert str(exc.value) == db.REST_NOT_JSON
    assert "SUPABASE_URL" in str(exc.value) and "supabase.co" not in str(exc.value)


class CatalogConn:
    def __init__(self, answers, fail=None):
        self.answers = list(answers)
        self.fail = fail
        self.queries = []
        self.closed = False

    async def fetch(self, sql, *args):
        self.queries.append((sql, args))
        if self.fail is not None:
            raise self.fail
        return self.answers.pop(0)

    async def close(self):
        self.closed = True

    def terminate(self):
        self.closed = True


async def test_public_names_reads_the_catalog_over_one_connection_and_closes_it(monkeypatch):
    conn = CatalogConn([[("reports",), ("failed_attempts",)], [("rank_investor_flows",)]])
    connect = AsyncMock(return_value=conn)
    monkeypatch.setattr(db.asyncpg, "connect", connect)

    tables, functions = await db.public_names(DB_URL)

    assert tables == {"reports", "failed_attempts"}
    assert functions == {"rank_investor_flows"}
    connect.assert_awaited_once_with(DB_URL, timeout=db.CATALOG_TIMEOUT_S,
                                     command_timeout=db.CATALOG_TIMEOUT_S, statement_cache_size=0)
    assert [sql for sql, _ in conn.queries] == [db._PUBLIC_TABLES, db._PUBLIC_FUNCTIONS]
    for sql, args in conn.queries:   # the catalog only: no app table is named
        assert "pg_catalog." in sql and args == ()
        assert "reports" not in sql
    assert conn.closed


@pytest.mark.parametrize("failure", [ConnectionRefusedError(f"refused {DB_URL}"),
                                     OSError(f"cannot reach {DB_URL}")])
async def test_public_names_without_a_connection_names_only_the_error_class(monkeypatch, failure):
    monkeypatch.setattr(db.asyncpg, "connect", AsyncMock(side_effect=failure))
    with pytest.raises(db.DBUnreachable) as exc:
        await db.public_names(DB_URL)
    assert str(exc.value) == type(failure).__name__
    assert DB_PASSWORD not in str(exc.value)
    assert exc.value.__cause__ is None and exc.value.__suppress_context__


async def test_public_names_gives_up_after_its_time_limit(monkeypatch):
    async def never(*args, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(db.asyncpg, "connect", never)
    with pytest.raises(db.DBUnreachable) as exc:
        await asyncio.wait_for(db.public_names(DB_URL, timeout=0.05), 5)
    assert str(exc.value) == "TimeoutError"


async def test_public_names_closes_the_connection_when_a_query_fails(monkeypatch):
    conn = CatalogConn([], fail=RuntimeError(f"query failed on {DB_URL}"))
    monkeypatch.setattr(db.asyncpg, "connect", AsyncMock(return_value=conn))
    with pytest.raises(db.DBUnreachable) as exc:
        await db.public_names(DB_URL)
    assert str(exc.value) == "RuntimeError"
    assert conn.closed
