from psycopg.errors import UniqueViolation

from . import queue
from .database import Connection, Pool
from .models import BindRequest, Permission, User


class BindingConflict(Exception):
    pass


async def get_user(pool: Pool, inn: str) -> User | None:
    async with pool.connection() as conn:
        cursor = await conn.execute("SELECT * FROM users WHERE inn = %s", (inn,))
        row = await cursor.fetchone()
        return User.model_validate(row) if row else None


async def bind(pool: Pool, request: BindRequest) -> User:
    """Create or retry a binding and enqueue its first SOAP call in one transaction."""
    permissions = sorted(set(request.permissions))
    async with pool.connection() as conn:
        cursor = await conn.execute(
            """
            INSERT INTO users (inn, full_name, phone, requested_permissions)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT DO NOTHING
            RETURNING *
            """,
            (request.inn, request.full_name, request.phone, permissions),
        )
        row = await cursor.fetchone()
        if row is not None:
            await queue.enqueue_binding(conn, row["id"])
            return User.model_validate(row)

        # Lock the existing user so only one concurrent retry can reset a failed binding.
        cursor = await conn.execute("SELECT * FROM users WHERE inn = %s FOR UPDATE", (request.inn,))
        existing = await cursor.fetchone()
        if existing is None:
            raise BindingConflict("Phone already has an active binding")

        if existing["status"] != "FAILED":
            user = User.model_validate(existing)
            if (
                user.full_name != request.full_name
                or user.phone != request.phone
                or user.requested_permissions != permissions
            ):
                raise BindingConflict("INN already has a different binding")
            return user

        try:
            cursor = await conn.execute(
                """
                UPDATE users
                SET full_name = %s, phone = %s, requested_permissions = %s,
                    status = 'PENDING', error = NULL, permissions = '{}'
                WHERE id = %s
                RETURNING *
                """,
                (request.full_name, request.phone, permissions, existing["id"]),
            )
        except UniqueViolation as exc:
            raise BindingConflict("Phone already has an active binding") from exc
        row = await cursor.fetchone()
        if row is None:
            raise BindingConflict("Failed to reset binding")

        await queue.enqueue_binding(conn, row["id"])
        return User.model_validate(row)


async def mark_in_progress(conn: Connection, user_id: int) -> None:
    await conn.execute("UPDATE users SET status = 'IN_PROGRESS' WHERE id = %s", (user_id,))


async def finish_binding(
    conn: Connection,
    user_id: int,
    *,
    error: str | None = None,
    permissions: tuple[Permission, ...] = (),
) -> None:
    await conn.execute(
        "UPDATE users SET status = %s, error = %s, permissions = %s WHERE id = %s",
        ("FAILED" if error else "COMPLETED", error, list(permissions), user_id),
    )
    await queue.remove(conn, user_id)
