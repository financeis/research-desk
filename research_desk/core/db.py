"""DB connections: Supabase REST client (service key) and a direct Postgres pool.

``SupabaseSQL`` is a thin fetch/execute adapter over the pool that returns rows
as plain dicts. Each fetch/execute borrows its own pooled connection; to run
several statements in one transaction (lock rows, check them, update, count,
roll back on a mismatch), ``SupabaseSQL.transaction()`` borrows one connection
for the whole block. The SQL itself lives with the area that owns the table.

Two reachability checks (for ``doctor``) name no table and read no row:
``rest_status`` (one GET of the REST root) and ``public_names`` (the table and
function names of the ``public`` schema, from the catalog). Both have a time
limit; their failure is ``DBUnreachable``, whose text is the error's class name
only — never the address, the key or the password.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Iterable, Optional

import asyncpg
import httpx
from supabase import Client, create_client

from research_desk.core import settings

REST_CHECK_TIMEOUT_S = 5.0
CATALOG_TIMEOUT_S = 5.0

# The catalog of the public schema: names only (pg_tables / pg_proc list every
# table and function whatever the user's rights on them).
_PUBLIC_TABLES = "select tablename from pg_catalog.pg_tables where schemaname = 'public'"
_PUBLIC_FUNCTIONS = ("select p.proname from pg_catalog.pg_proc p "
                     "join pg_catalog.pg_namespace n on n.oid = p.pronamespace "
                     "where n.nspname = 'public'")


class DBUnreachable(Exception):
    """A reachability check got no usable answer. ``str()`` is the error's class name only."""


def supabase_client(url: str, service_key: str) -> Client:
    """Supabase REST client authenticated with the service key."""
    return create_client(url, service_key)


def rest_status(url: str, service_key: str, *, timeout: float = REST_CHECK_TIMEOUT_S,
                transport: Optional[httpx.BaseTransport] = None) -> int:
    """The HTTP status of one GET of the REST root ``<url>/rest/v1/`` with the headers supabase-py
    sends (``apikey`` and ``Authorization: Bearer``). That root answers only a service (secret)
    key: 200 means the address and the key work; 401/403 mean the key is refused. Names no table
    and reads no body. ``DBUnreachable`` when there is no answer within ``timeout`` seconds or the
    address cannot be used. ``transport``: tests answer without a network."""
    target = url.rstrip("/") + "/rest/v1/"
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    try:
        with httpx.Client(timeout=timeout, transport=transport, follow_redirects=False) as client:
            with client.stream("GET", target, headers=headers) as response:
                return response.status_code
    except Exception as exc:   # httpx errors, a malformed address
        raise DBUnreachable(type(exc).__name__) from None


async def public_names(url: str, *, timeout: float = CATALOG_TIMEOUT_S) -> tuple[frozenset[str], frozenset[str]]:
    """(table names, function names) of the ``public`` schema over one direct connection to
    ``url``, read from the catalog (no row of any table). The connection is opened and closed
    here, within about ``timeout`` seconds for each step; ``DBUnreachable`` otherwise."""
    try:
        conn = await asyncio.wait_for(
            asyncpg.connect(url, timeout=timeout, command_timeout=timeout, statement_cache_size=0),
            timeout * 2)
    except Exception as exc:   # refused, timed out, wrong password, malformed address
        raise DBUnreachable(type(exc).__name__) from None
    try:
        tables = await conn.fetch(_PUBLIC_TABLES)
        functions = await conn.fetch(_PUBLIC_FUNCTIONS)
    except Exception as exc:
        raise DBUnreachable(type(exc).__name__) from None
    finally:
        try:
            await asyncio.wait_for(conn.close(), timeout)
        except Exception:
            conn.terminate()
    return frozenset(row[0] for row in tables), frozenset(row[0] for row in functions)


async def create_pool(url: Optional[str] = None, *, max_size: int) -> asyncpg.Pool:
    """asyncpg pool for ``url`` (default SUPABASE_DB_URL; MissingSetting if unset).

    statement_cache_size=0 is required when the URL points at Supabase's
    transaction pooler (port 6543): pgbouncer in transaction mode does not
    keep named prepared statements across pooled connections. Direct
    connections (port 5432) tolerate caching, so disabling it is harmless.
    """
    url = url or settings.supabase_db_url()
    if not url:
        raise settings.MissingSetting("SUPABASE_DB_URL")
    return await asyncpg.create_pool(url, min_size=1, max_size=max_size,
                                     statement_cache_size=0)


class SupabaseSQL:
    """fetch/execute over an asyncpg pool; rows come back as dicts."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @classmethod
    async def from_env(cls, *, max_size: int) -> "SupabaseSQL":
        """Adapter on a new pool for SUPABASE_DB_URL (MissingSetting if unset)."""
        return cls(await create_pool(max_size=max_size))

    async def close(self) -> None:
        await self._pool.close()

    async def fetch(self, sql: str, args: Iterable[Any] = ()) -> list[dict]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [dict(r) for r in rows]

    async def execute(self, sql: str, args: Iterable[Any] = ()) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(sql, *args)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator["SQLTransaction"]:
        """One pooled connection with one open transaction for the whole ``async with`` block.

        Every fetch/execute on the yielded object runs on that connection, inside that
        transaction. The block ending normally commits. Any exception leaving the block
        (an ``Exception``, or a cancellation / Ctrl+C) rolls back first and then propagates,
        so nothing done inside the block is kept.
        """
        async with self._pool.acquire() as conn:
            transaction = conn.transaction()
            await transaction.start()
            try:
                yield SQLTransaction(conn)
            except BaseException:
                await transaction.rollback()
                raise
            await transaction.commit()


class SQLTransaction:
    """fetch/execute on the one connection of an open ``SupabaseSQL.transaction()``."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def fetch(self, sql: str, args: Iterable[Any] = ()) -> list[dict]:
        rows = await self._conn.fetch(sql, *args)
        return [dict(r) for r in rows]

    async def execute(self, sql: str, args: Iterable[Any] = ()) -> None:
        await self._conn.execute(sql, *args)
