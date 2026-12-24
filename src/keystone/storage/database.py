"""One pool of Postgres connections, shared by LangGraph's checkpointer and store and by keystone's own tables. The
latter's schema is kept by Alembic (`migrations/`), under names that start with `keystone_`."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel

from keystone.core.background import Background
from keystone.core.errors import ConfigError, KeystoneError, require_extra
from keystone.core.plugins import import_object
from keystone.storage.config import StorageConfig
from keystone.storage.states import delete_steps, mark_ended

log = logging.getLogger(__name__)

MIGRATIONS = Path(__file__).parent / "migrations"
VERSION_TABLE = "keystone_version"
Values = Sequence[Any] | Mapping[str, Any]
PAUSES = (0.5, 1.0, 2.0, 4.0)
"""Seconds between the tries of what may be done twice."""
RESTED_SECONDS = 1.0
"""A connection used this lately is taken as it is."""
LOCK = 5_497_853_190_321_044
"""The advisory lock that lets one process at a time change the tables."""
ASKS_AGAIN_S = 0.2


class StorageError(KeystoneError):
    code = "storage.unavailable"


def _address(url: str) -> str:
    """Where the database is, without who signs in."""
    parts = urlsplit(url)
    return f"{parts.hostname or 'localhost'}{f':{parts.port}' if parts.port else ''}{parts.path}"


def _unreachable(url: str) -> StorageError:
    return StorageError(f"the database at {_address(url)} can't be reached",
                        fix="check storage.url, and that the database runs and lets you in")


AWAY = ("08", "57P", "53300")
"""How the codes begin with which a database that is there refuses a connection, or ends it: it starts, stops, or has
no room."""


@contextlib.contextmanager
def _told_when_away(url: str) -> Iterator[None]:
    """A database that can't be reached is a `StorageError`, whatever the driver calls it; what it says of a statement
    (a deadlock, a duplicate) stays as it is."""
    from psycopg import OperationalError

    try:
        yield
    except OperationalError as exc:
        if exc.sqlstate is None or exc.sqlstate.startswith(AWAY):
            raise _unreachable(url) from exc
        raise


class Storage:
    """The database of one project. `open()` it before use and `close()` it at the end; a connection belongs to the
    event loop it was opened on, so a new loop opens it anew."""

    def __init__(self, config: StorageConfig) -> None:
        self.config = config
        self.url = (config.url.get_secret_value() if config.url else "").replace("postgres://", "postgresql://", 1)
        if not self.url.startswith("postgresql://"):
            raise ConfigError("storage.url is no Postgres address", fix="write it as postgresql://user:password@host/name")
        self._pool: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._opening = asyncio.Lock()
        self.checkpointer: Any = None
        self.store: Any = None
        self._tidying = Background()

    @property
    def is_open(self) -> bool:
        return self._pool is not None and self._loop is asyncio.get_running_loop()

    async def open(self) -> bool:
        """Connect, and bring the tables up to date. True when it was not open yet."""
        if self.is_open:
            return False
        if self._loop is not asyncio.get_running_loop():
            self._loop, self._opening, self._pool = asyncio.get_running_loop(), asyncio.Lock(), None
        async with self._opening:
            if self._pool is not None:
                return False
            pool = await self._connected()
            try:
                await self._prepare(pool)
            except BaseException:
                await pool.close()
                raise
            self._pool = pool
            return True

    async def close(self) -> None:
        if self.is_open:
            await self._tidying.settled()
            await self.settle()
        pool, self._pool, self.checkpointer, self.store = self._pool, None, None, None
        if pool is not None and self._loop is asyncio.get_running_loop():
            await pool.close()

    async def settle(self, thread: str | None = None) -> None:
        """Save what of a chat's state, or of all, is not saved yet: its run stops here. Where that can't be done, the
        chat goes on from what was saved before."""
        if not self.is_open:
            return
        try:
            await self.checkpointer.settle(thread)
        except Exception as exc:  # the run has stopped already, and says why itself
            log.warning("the last state of a chat was not saved: %s", exc)

    async def ended(self, thread: str) -> None:
        """A question of this chat has ended: the states it went through are deleted, beside what goes on."""
        most = self.config.keep_states
        if most == "all" or not self.is_open:
            return
        await self.settle(thread)
        try:
            async with self.connection() as conn:
                await mark_ended(conn, thread)
        except Exception as exc:
            log.warning("a chat's old states are kept until its next question ends: %s", exc)
        else:
            self._tidying.start(self._tidied(thread, most + 1))  # changing one goes on from the state before it

    async def _tidied(self, thread: str, most: int) -> None:
        try:
            async with self.connection() as conn:
                await delete_steps(conn, thread, most)
        except Exception as exc:
            log.warning("a chat's old states are kept until its next question ends: %s", exc)

    async def ping(self) -> bool:
        """Whether the database answers."""
        with contextlib.suppress(Exception):
            async with self.connection() as conn:
                await conn.execute("SELECT 1")
                return True
        return False

    @contextlib.asynccontextmanager
    async def connection(self) -> AsyncIterator[Any]:
        """A connection of the pool: each statement commits by itself; group several with `conn.transaction()`."""
        if not self.is_open:
            raise StorageError("the storage is not open", fix="await keystone.open() first")
        with _told_when_away(self.url):
            async with self._pool.connection() as conn:
                yield conn

    async def patiently[T](self, act: Callable[[], Awaitable[T]]) -> T:
        """Do what may be done twice, and again while the database is away for a moment: it is restarted, or another
        one takes its place."""
        for pause in PAUSES:
            try:
                with _told_when_away(self.url):
                    return await act()
            except StorageError as exc:
                log.warning("%s; trying again in %s s", exc, pause)
                await asyncio.sleep(pause)
        with _told_when_away(self.url):
            return await act()

    async def rows(self, query: str, values: Values = ()) -> list[dict[str, Any]]:
        """What one statement gives."""
        async with self.connection() as conn:
            found: list[dict[str, Any]] = await (await conn.execute(query, values)).fetchall()
        return found

    async def row(self, query: str, values: Values = ()) -> dict[str, Any] | None:
        """The first row it gives, if any."""
        async with self.connection() as conn:
            found: dict[str, Any] | None = await (await conn.execute(query, values)).fetchone()
        return found

    async def records[T: BaseModel](self, kind: type[T], query: str, values: Values = ()) -> list[T]:
        """What it gives as `body`, each a record of that kind."""
        return [kind.model_validate(row["body"]) for row in await self.rows(query, values)]

    async def record[T: BaseModel](self, kind: type[T], query: str, values: Values = ()) -> T | None:
        """The first of them, if any."""
        return next(iter(await self.records(kind, query, values)), None)

    async def count(self, where: str, values: Values = ()) -> int:
        """How many rows there are. `where`: the table and its conditions, as `table WHERE …`."""
        async with self.connection() as conn:
            return await counted(conn, where, values)

    async def do(self, query: str, values: Values = ()) -> int:
        """Run a statement that gives nothing; how many rows it changed."""
        async with self.connection() as conn:
            return int((await conn.execute(query, values)).rowcount)

    async def _connected(self) -> Any:
        require_extra("psycopg_pool", "storage")
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        # no prepared statements: a pooler between us and the database may hand each statement to another connection
        pool = AsyncConnectionPool(self.url, min_size=1, max_size=self.config.pool_size, open=False,
                                   timeout=self.config.timeout_seconds, check=_still_there,
                                   configure=_without_nul,
                                   kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None})
        try:
            with _told_when_away(self.url):
                await pool.open(wait=True, timeout=self.config.timeout_seconds)
        except StorageError:
            await pool.close()
            raise
        return pool

    async def _prepare(self, pool: Any) -> None:
        from langgraph.store.postgres.aio import AsyncPostgresStore

        from keystone.storage.checkpoints import SparingSaver

        checkpointer = SparingSaver(pool, self.patiently, serde=serializer(self.config.checkpoint_types))
        store = AsyncPostgresStore(pool)
        if self.config.migrate:
            async with _alone(pool):
                await asyncio.to_thread(migrate, self.url)
                await checkpointer.setup()
                await store.setup()
        elif await asyncio.to_thread(is_outdated, self.url):
            raise StorageError("the database's tables are not up to date", fix="run `keystone migrate`")
        self.checkpointer, self.store = checkpointer, store


async def _still_there(conn: Any) -> None:
    """Whether the database still answers on this connection, asked where it has rested: asked each time, a busy server
    would do it as often as anything else."""
    from psycopg_pool import AsyncConnectionPool

    now = time.monotonic()
    if now - getattr(conn, "looked_at", 0.0) > RESTED_SECONDS:
        await AsyncConnectionPool.check_connection(conn)
    conn.looked_at = now


async def counted(conn: Any, where: str, values: Values = ()) -> int:
    """The same inside a transaction."""
    row = await (await conn.execute(f"SELECT count(*) AS n FROM {where}", values)).fetchone()  # noqa: S608 - a store's own
    return int(row["n"])


@contextlib.asynccontextmanager
async def _alone(pool: Any) -> AsyncIterator[None]:
    """One process at a time. It asks again and again instead of waiting inside the database: a statement that waits
    there would hold up the indexes that LangGraph builds beside running work."""
    async with pool.connection() as conn:
        while not (await (await conn.execute("SELECT pg_try_advisory_lock(%s) AS got", (LOCK,))).fetchone())["got"]:  # noqa: ASYNC110  # held by another process
            await asyncio.sleep(ASKS_AGAIN_S)
        try:
            yield
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK,))


def storable(value: Any) -> Any:
    """The value without the character NUL: Postgres keeps none in a text, and can't look into JSON that has one."""
    if isinstance(value, str):
        return value.replace("\0", "")
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    return [storable(v) for v in value] if isinstance(value, list | tuple) else value


async def _without_nul(conn: Any) -> None:
    """Every text and every JSON sent over this connection is `storable`, whoever sends it."""
    from psycopg.types.json import set_json_dumps
    from psycopg.types.string import StrBinaryDumper, StrDumper, StrDumperUnknown

    for kind in (StrBinaryDumper, StrDumper, StrDumperUnknown):  # the last one is what a plain `%s` takes
        conn.adapters.register_dumper(str, type(kind.__name__, (kind,), {
            "dump": lambda self, text, dump=kind.dump: dump(self, storable(text))}))
    set_json_dumps(lambda value: json.dumps(storable(value)), conn)


def serializer(types: Iterable[str] = ()) -> Any:
    """What a checkpoint may rebuild: LangGraph's own safe types and the classes named. Anything else comes back as
    plain data, so nobody who can write to the database can have a class of their choice made."""
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    return JsonPlusSerializer(allowed_msgpack_modules=[
        (made.__module__, made.__qualname__) for made in map(import_object, types)])


def _alembic(url: str) -> Any:
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    config.attributes["url"] = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return config


def migrate(url: str) -> None:
    """Bring keystone's own tables up to date. Blocking."""
    from alembic import command

    command.upgrade(_alembic(url), "head")


def is_outdated(url: str) -> bool:
    """Whether the tables are older than this version of keystone expects. Blocking."""
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, pool
    from sqlalchemy.exc import OperationalError

    config = _alembic(url)
    engine = create_engine(config.attributes["url"], poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            now = MigrationContext.configure(conn, opts={"version_table": VERSION_TABLE}).get_current_revision()
    except OperationalError as exc:
        raise _unreachable(url) from exc
    return now != ScriptDirectory.from_config(config).get_current_head()
