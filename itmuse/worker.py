import asyncio
import logging
from dataclasses import dataclass
from typing import Literal

import httpx

from . import audit, queue, soap, users
from .database import Connection, Pool
from .queue import Job, Step
from .rate_limit import RateLimiter

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3

_soap_lock = asyncio.Lock()


def build_request(job: Job) -> bytes:
    if job.step == "BIND":
        return soap.bind_request(job.phone, job.requested_permissions)
    if job.step in ("BIND_MESSAGE", "STATUS_MESSAGE"):
        assert job.message_id
        return soap.message_request(job.message_id)
    assert job.application_id
    return soap.status_request(job.application_id)


@dataclass(frozen=True)
class Transition:
    step: Step | Literal["COMPLETED", "FAILED"]
    message_id: str | None = None
    application_id: str | None = None
    error: str | None = None


def transition(job: Job, reply: soap.Reply) -> Transition:
    """State machine transitions."""
    match job.step, reply.status:
        case "BIND", "ACCEPTED":
            return Transition("BIND_MESSAGE", message_id=reply.message_id)
        case "STATUS", "ACCEPTED":
            return Transition("STATUS_MESSAGE", reply.message_id, job.application_id)

        case "BIND_MESSAGE" | "STATUS_MESSAGE", "PROCESSING":
            return Transition(job.step, job.message_id, job.application_id)

        case "BIND_MESSAGE", "COMPLETED":
            if not reply.application_id:
                return Transition("FAILED", error="Expected an application ID")
            return Transition("STATUS", application_id=reply.application_id)

        case "STATUS_MESSAGE", "IN_PROGRESS":
            return Transition("STATUS", application_id=job.application_id)
        case "STATUS_MESSAGE", "FAILED":
            return Transition("FAILED", error="Binding rejected")
        case "STATUS_MESSAGE", "COMPLETED":
            if not reply.inn:
                return Transition("FAILED", error="Expected a confirmed INN")
            if reply.inn != job.inn:
                return Transition("FAILED", error="Confirmed INN differs from the submitted INN")
            return Transition("COMPLETED")

        case _:
            return Transition("FAILED", error=f"Unexpected {reply.status} in {job.step}")


async def handle_response(conn: Connection, job: Job, exchange: soap.CallResult) -> None:
    if isinstance(exchange.result, soap.SoapError):
        error = exchange.result
        await audit.record_incoming(conn, job, exchange, job.reference, str(error))
        if error.retryable and job.failures + 1 < MAX_ATTEMPTS:
            await queue.reschedule(
                conn,
                job,
                job.step,
                message_id=job.message_id,
                application_id=job.application_id,
                failures=job.failures + 1,
            )
            return

        await users.finish_binding(conn, job.user_id, error=str(error))
        return

    reply = exchange.result
    outcome = transition(job, reply)
    reference = reply.message_id or reply.application_id or job.reference
    await audit.record_incoming(conn, job, exchange, reference, outcome.error)
    if outcome.step == "FAILED":
        await users.finish_binding(conn, job.user_id, error=outcome.error)
        return
    if outcome.step == "COMPLETED":
        await users.finish_binding(conn, job.user_id, permissions=reply.permissions)
        return
    if job.step == "BIND":
        await users.mark_in_progress(conn, job.user_id)
    await queue.reschedule(
        conn,
        job,
        outcome.step,
        message_id=outcome.message_id,
        application_id=outcome.application_id,
    )


class Worker:
    def __init__(self, pool: Pool, client: httpx.AsyncClient, url: str) -> None:
        self.pool = pool
        self.client = client
        self.url = url
        self.limits = RateLimiter()

    async def step(self) -> bool:
        """Complete one SOAP exchange, or return False if there is no eligible work."""
        if _soap_lock.locked():
            return False
        async with _soap_lock:
            async with self.pool.connection() as conn:
                job = await queue.next_job(conn, self.limits)
                if job is None:
                    return False
                payload = build_request(job)
                await audit.record_outgoing(conn, job, payload)

            if job.step == "STATUS":
                self.limits.record_poll(job.application_id)
            elif job.step in ("BIND_MESSAGE", "STATUS_MESSAGE"):
                self.limits.record_poll()

            exchange = await soap.call(self.client, self.url, payload)
            async with self.pool.connection() as conn:
                await handle_response(conn, job, exchange)
            return True

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                if await self.step():
                    continue
            except Exception:
                logger.exception("SOAP exchange failed, leaving the job queued")
            await asyncio.sleep(0.25)
