"""What a person does to a running question, whichever server works on it: stop it, send it a message, have it answer
now. Another server's run gets an order through the database, which that server looks for while it has runs."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from keystone.core.background import Background
from keystone.server.run import RunKey
from keystone.server.runs import LOOK_S, RunRegistry
from keystone.storage import Order, Orders, RunRecord, StorageError

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.server")
CANCEL, STEER, ANSWER_NOW, STOP_CALL = "cancel", "steer", "answer_now", "stop_call"
TAKEN_WITHIN_S = 5.0
"""An order not taken by then finds no server that works on the run."""
DONE_WITHIN_S = 60.0
"""A run that is stopped ends its write first."""


class Reach:
    def __init__(self, keystone: Keystone, runs: RunRegistry, orders: Orders | None) -> None:
        self.keystone = keystone
        self.runs = runs
        self.orders = orders
        self._doing = Background()

    async def cancel(self, key: RunKey) -> bool:
        """Stop a run. One whose server is gone is stopped by the server that takes it over."""
        run = await self.runs.get(key)
        if isinstance(run, RunRecord):
            return run.outcome is None and await self._ordered(run, CANCEL, {})
        return await self.runs.cancel(key)

    async def steer(self, thread: str, text: str, call_id: str | None = None, *, by_agent: bool = False) -> bool:
        return await self._to_running(thread, STEER, {"text": text, "call_id": call_id, "by_agent": by_agent})

    async def answer_now(self, thread: str) -> bool:
        return await self._to_running(thread, ANSWER_NOW, {})

    async def stop_call(self, thread: str, call_id: str) -> bool:
        return await self._to_running(thread, STOP_CALL, {"call_id": call_id})

    async def _to_running(self, thread: str, kind: str, body: dict[str, Any]) -> bool:
        run = await self.runs.running(thread)
        if isinstance(run, RunRecord):
            return await self._ordered(run, kind, body)
        return run is not None and await self._do(run.key, kind, body)

    async def _do(self, key: RunKey, kind: str, body: dict[str, Any]) -> bool:
        if kind == CANCEL:
            return await self.runs.cancel(key)
        if kind == STEER:
            return self.keystone.steer(key[0], body["text"], body["call_id"], by_agent=body["by_agent"])
        if kind == STOP_CALL:
            return self.keystone.stop_call(key[0], body["call_id"])
        return self.keystone.answer_now(key[0])

    async def _ordered(self, run: RunRecord, kind: str, body: dict[str, Any]) -> bool:
        if self.orders is None:
            return False
        order, since = await self.orders.give(*run.key, kind, body), time.monotonic()
        while time.monotonic() - since < DONE_WITHIN_S:
            if (done := await self.orders.answered(order)) is not None:
                return done
            if time.monotonic() - since > TAKEN_WITHIN_S and not await self.orders.taken(order):
                now = await self.runs.get(run.key)
                gone = kind == CANCEL and now is not None and now.outcome is None
                if gone or await self.orders.withdraw(order):  # a stop stays, for the server that takes the run over
                    return False
            await asyncio.sleep(LOOK_S / 5)
        return False

    async def watch(self) -> None:
        """Do what is asked of the runs here, as long as there are any."""
        while self.orders is not None and self.runs.records is not None:
            try:
                for order in await self.orders.take(self.runs.records.server) if self.runs.here() else []:
                    self._doing.start(self._obey(self.orders, order))
            except StorageError as exc:
                log.warning("orders could not be read: %s", exc)
            await asyncio.sleep(LOOK_S)

    async def _obey(self, orders: Orders, order: Order) -> None:
        done = False
        try:
            done = await self._do((order.thread, order.run_id), order.kind, order.body)
        finally:
            try:
                await orders.answer(order.id, done)
            except StorageError as exc:
                log.warning("an order's answer could not be kept: %s", exc)

