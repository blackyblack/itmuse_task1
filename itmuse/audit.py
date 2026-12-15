from .database import Connection
from .queue import Job
from .soap import CallResult


async def record_outgoing(conn: Connection, job: Job, payload: bytes) -> None:
    await conn.execute(
        """
        INSERT INTO soap_audit
            (direction, method_name, related_user_id, related_message_id, payload)
        VALUES ('OUTGOING', %s, %s, %s, %s)
        """,
        (job.method, job.user_id, job.reference, payload),
    )


async def record_incoming(
    conn: Connection,
    job: Job,
    exchange: CallResult,
    reference: str | None,
    error: str | None,
) -> None:
    await conn.execute(
        """
        INSERT INTO soap_audit
            (direction, method_name, related_user_id, related_message_id, payload,
             http_status, soap_status, error_text)
        VALUES ('INCOMING', %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            job.method,
            job.user_id,
            reference,
            exchange.payload,
            exchange.http_status,
            exchange.result.status,
            error,
        ),
    )
