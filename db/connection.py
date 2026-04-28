"""Pooled MySQL connection helper.

All queries should go through ``execute`` / ``executemany`` / ``fetch_all``
so callers cannot accidentally bypass parameterization.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, Sequence

import mysql.connector
from mysql.connector import pooling

from config.settings import DB_HOST, DB_NAME, DB_PASSWORD, DB_PORT, DB_USER

logger = logging.getLogger(__name__)

_POOL: pooling.MySQLConnectionPool | None = None


def _build_pool() -> pooling.MySQLConnectionPool:
    return pooling.MySQLConnectionPool(
        pool_name="nse_public_pool",
        pool_size=4,
        pool_reset_session=True,
        host=DB_HOST,
        port=DB_PORT,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_NAME,
        autocommit=False,
        charset="utf8mb4",
        use_unicode=True,
    )


def _pool() -> pooling.MySQLConnectionPool:
    global _POOL
    if _POOL is None:
        _POOL = _build_pool()
    return _POOL


@contextmanager
def get_connection() -> Iterator[mysql.connector.MySQLConnection]:
    conn = _pool().get_connection()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def get_cursor(dictionary: bool = False) -> Iterator[Any]:
    with get_connection() as conn:
        cursor = conn.cursor(dictionary=dictionary)
        try:
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()


def execute(sql: str, params: Sequence[Any] | None = None) -> int:
    with get_cursor() as cur:
        cur.execute(sql, params or ())
        return cur.rowcount


def executemany(sql: str, rows: Iterable[Sequence[Any]]) -> int:
    rows = list(rows)
    if not rows:
        return 0
    with get_cursor() as cur:
        cur.executemany(sql, rows)
        return cur.rowcount


def fetch_all(sql: str, params: Sequence[Any] | None = None, dictionary: bool = True) -> list[Any]:
    with get_cursor(dictionary=dictionary) as cur:
        cur.execute(sql, params or ())
        return cur.fetchall()


def fetch_one(sql: str, params: Sequence[Any] | None = None, dictionary: bool = True) -> Any:
    with get_cursor(dictionary=dictionary) as cur:
        cur.execute(sql, params or ())
        return cur.fetchone()


def bulk_upsert(table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]],
                update_columns: Sequence[str], batch_size: int = 1000) -> int:
    """INSERT ... ON DUPLICATE KEY UPDATE in batches.

    ``columns`` is the full insert column list; ``update_columns`` is the
    subset that gets refreshed when the unique key already exists.
    """
    rows = list(rows)
    if not rows:
        return 0

    placeholders = ", ".join(["%s"] * len(columns))
    col_list = ", ".join(f"`{c}`" for c in columns)
    update_clause = ", ".join(f"`{c}`=VALUES(`{c}`)" for c in update_columns)
    sql = (
        f"INSERT INTO `{table}` ({col_list}) VALUES ({placeholders}) "
        f"ON DUPLICATE KEY UPDATE {update_clause}"
    )

    total = 0
    for i in range(0, len(rows), batch_size):
        chunk = rows[i:i + batch_size]
        with get_cursor() as cur:
            cur.executemany(sql, chunk)
            total += cur.rowcount
    return total
