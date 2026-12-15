from dataclasses import dataclass
from typing import Literal

from .database import Connection
from .models import Permission
from .rate_limit import RateLimiter

Step = Literal["BIND", "BIND_MESSAGE", "STATUS", "STATUS_MESSAGE"]


@dataclass(frozen=True)
class Job:
    user_id: int
    inn: str
    phone: str
    requested_permissions: list[Permission]
    step: Step
    message_id: str | None
    application_id: str | None
    failures: int

    @property
    def method(self) -> str:
        return {
            "BIND": "SendMessageRequest",
            "BIND_MESSAGE": "GetMessageRequest",
            "STATUS": "GetBindPartnerStatusRequest",
            "STATUS_MESSAGE": "GetMessageRequest",
        }[self.step]

    @property
    def reference(self) -> str | None:
        if self.step in ("BIND_MESSAGE", "STATUS_MESSAGE"):
            return self.message_id
        return self.application_id


async def next_job(conn: Connection, limits: RateLimiter) -> Job | None:
    """Select the oldest eligible job."""
    cursor = await conn.execute(
        """
        SELECT q.user_id, u.inn, u.phone, u.requested_permissions,
               q.step, q.message_id, q.application_id, q.failures
        FROM soap_queue q JOIN users u ON u.id = q.user_id
        WHERE q.available_at <= statement_timestamp()
          AND (q.step = 'BIND' OR %s)
          AND (q.step <> 'STATUS' OR q.application_id <> ALL(%s::text[]))
        ORDER BY q.available_at, q.user_id
        LIMIT 1
        """,
        (limits.polls_allowed(), limits.blocked_applications()),
    )
    row = await cursor.fetchone()
    return Job(**row) if row else None


async def enqueue_binding(conn: Connection, user_id: int) -> None:
    # Creates BIND step automatically.
    await conn.execute("INSERT INTO soap_queue (user_id) VALUES (%s)", (user_id,))


async def reschedule(
    conn: Connection,
    job: Job,
    step: Step,
    *,
    message_id: str | None = None,
    application_id: str | None = None,
    failures: int = 0,
) -> None:
    delay = 2**failures if failures else 0
    await conn.execute(
        """
        UPDATE soap_queue SET step = %s, message_id = %s, application_id = %s, failures = %s,
            available_at = clock_timestamp() + %s * interval '1 second'
        WHERE user_id = %s
        """,
        (step, message_id, application_id, failures, delay, job.user_id),
    )


async def remove(conn: Connection, user_id: int) -> None:
    await conn.execute("DELETE FROM soap_queue WHERE user_id = %s", (user_id,))
