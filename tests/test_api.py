import asyncio
from collections.abc import AsyncIterator
from unittest.mock import Mock
from xml.etree import ElementTree as ET

import httpx
import pytest

from itmuse import soap
from itmuse.database import Pool
from itmuse.rate_limit import POLL_INTERVAL
from itmuse.worker import Worker

USER = {
    "full_name": "Test User",
    "phone": "+79990000001",
    "inn": "012345678901",
    "permissions": ["INCOME_LIST", "TAX_PAYMENT"],
}


async def test_concurrent_bindings_queue_once(api: httpx.AsyncClient, pool: Pool) -> None:
    duplicate = {**USER, "permissions": ["TAX_PAYMENT", "INCOME_LIST"]}
    responses = await asyncio.gather(
        api.post("/api/users/bind", json=USER),
        api.post("/api/users/bind", json=duplicate),
    )
    assert [r.status_code for r in responses] == [202, 202]
    lookup = await api.get(f"/api/users/{USER['inn']}")
    assert lookup.json() == responses[0].json() == responses[1].json()
    assert lookup.json()["status"] == "PENDING"
    async with pool.connection() as conn:
        results = await (await conn.execute("SELECT * FROM soap_queue")).fetchall()
        assert len(results) == 1

    conflict = await api.post("/api/users/bind", json={**USER, "full_name": "Different"})
    assert conflict.status_code == 409


async def test_phone_cannot_be_bound_to_another_inn(api: httpx.AsyncClient) -> None:
    assert (await api.post("/api/users/bind", json=USER)).status_code == 202
    other = {**USER, "inn": "999999999999"}
    conflict = await api.post("/api/users/bind", json=other)
    assert conflict.status_code == 409
    assert (await api.get(f"/api/users/{other['inn']}")).status_code == 404


async def test_invalid_submission_leaves_no_user(api: httpx.AsyncClient) -> None:
    response = await api.post("/api/users/bind", json={**USER, "permissions": []})
    assert response.status_code == 422
    assert (await api.get(f"/api/users/{USER['inn']}")).status_code == 404


def response(body: str, code: int = 200) -> httpx.Response:
    envelope = (
        f'<s:Envelope xmlns:s="{soap.SOAP}" xmlns:a="{soap.ASYNC}" xmlns:f="{soap.PARTNER}">'
        f"<s:Body>{body}</s:Body></s:Envelope>"
    )
    return httpx.Response(code, content=envelope)


def accepted(message_id: str) -> httpx.Response:
    return response(
        f"<a:SendMessageResponse><a:MessageId>{message_id}</a:MessageId></a:SendMessageResponse>"
    )


def message(payload: str) -> httpx.Response:
    return response(
        "<a:GetMessageResponse><a:ProcessingStatus>COMPLETED</a:ProcessingStatus>"
        f"<a:Message>{payload}</a:Message></a:GetMessageResponse>"
    )


def application(app_id: str = "app") -> httpx.Response:
    return message(
        f"<f:PostBindPartnerWithPhoneResponse><f:Id>{app_id}</f:Id>"
        "</f:PostBindPartnerWithPhoneResponse>"
    )


def status(result: str, inn: str = "", permission: str = "TAX_PAYMENT") -> httpx.Response:
    details = f"<f:Inn>{inn}</f:Inn><f:Permissions>{permission}</f:Permissions>" if inn else ""
    return message(
        f"<f:GetBindPartnerStatusResponse><f:Result>{result}</f:Result>"
        f"{details}</f:GetBindPartnerStatusResponse>"
    )


class Emulator:
    def __init__(self) -> None:
        self.replies: list[httpx.Response | httpx.RequestError] = []
        self.requests: list[bytes] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.content)
        reply = self.replies.pop(0)
        if isinstance(reply, httpx.RequestError):
            raise reply
        return reply


@pytest.fixture
def emulator() -> Emulator:
    return Emulator()


@pytest.fixture
async def worker(pool: Pool, emulator: Emulator) -> AsyncIterator[Worker]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(emulator)) as client:
        yield Worker(pool, client, "http://emulator/soap")


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Mock:
    clock = Mock(return_value=0.0)
    monkeypatch.setattr("itmuse.rate_limit.monotonic", clock)
    return clock


async def expire_retry_delay(pool: Pool) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE soap_queue SET available_at = available_at - interval '6 seconds'"
        )


async def test_binding_and_audit(
    api: httpx.AsyncClient, pool: Pool, worker: Worker, emulator: Emulator, clock: Mock
) -> None:
    processing = (
        "<a:GetMessageResponse><a:ProcessingStatus>IN_PROGRESS</a:ProcessingStatus>"
        "</a:GetMessageResponse>"
    )
    replies = [
        accepted("bind"),
        response(processing),
        application(),
        accepted("check-1"),
        response(processing),
        status("IN_PROGRESS"),
        accepted("check-2"),
        status("COMPLETED", "012345678901"),
    ]
    emulator.replies.extend(replies)
    assert (await api.post("/api/users/bind", json=USER)).status_code == 202
    path = f"/api/users/{USER['inn']}"
    for index in range(len(replies)):
        assert await worker.step()
        if index < len(replies) - 1:
            assert (await api.get(path)).json()["status"] == "IN_PROGRESS"
        if index >= 1:
            assert not await worker.step()
        clock.return_value += POLL_INTERVAL

    user = (await api.get(path)).json()
    assert user["status"] == "COMPLETED"
    assert user["permissions"] == ["TAX_PAYMENT"]
    assert user["requested_permissions"] == USER["permissions"]
    assert (await api.post("/api/users/bind", json=USER)).json() == user
    assert not await worker.step()

    requests = [ET.fromstring(raw) for raw in emulator.requests]
    assert (
        requests[3].findtext(
            "s:Body/a:SendMessageRequest/a:Message/f:GetBindPartnerStatusRequest/f:Id",
            namespaces=soap.NS,
        )
        == "app"
    )
    assert [r.findtext(".//a:MessageId", namespaces=soap.NS) for r in requests] == [
        None,
        "bind",
        "bind",
        None,
        "check-1",
        "check-1",
        None,
        "check-2",
    ]
    async with pool.connection() as conn:
        history = await (await conn.execute("SELECT * FROM soap_audit ORDER BY id")).fetchall()
    assert [row["payload"] for row in history[::2]] == emulator.requests
    assert [row["payload"] for row in history[1::2]] == [r.content for r in replies]
    assert history[-1]["soap_status"] == "COMPLETED"


@pytest.mark.parametrize(
    "final",
    [
        status("FAILED"),
        status("COMPLETED", "999999999999"),
        status("COMPLETED", "012345678901", "UNKNOWN_PERMISSION"),
        application(),
    ],
    ids=["rejected", "wrong-inn", "unknown-permission", "application-instead-of-status"],
)
async def test_failed_binding_allows_retry(
    api: httpx.AsyncClient,
    pool: Pool,
    worker: Worker,
    emulator: Emulator,
    final: httpx.Response,
    clock: Mock,
) -> None:
    emulator.replies = [accepted("bind"), application(), accepted("check"), final]
    await api.post("/api/users/bind", json=USER)
    for _ in range(4):
        assert await worker.step()
        clock.return_value += 5
    lookup = await api.get(f"/api/users/{USER['inn']}")
    assert lookup.status_code == 200
    failed = lookup.json()
    assert failed["status"] == "FAILED"
    assert failed["permissions"] == []
    assert failed["error"]
    assert not await worker.step()
    retry = await api.post("/api/users/bind", json=USER)
    assert retry.status_code == 202
    assert retry.json() == retry.json()
    assert retry.json()["status"] == "PENDING"
    assert retry.json()["error"] is None
    async with pool.connection() as conn:
        cursor = await conn.execute("SELECT user_id FROM soap_queue")
        assert len(await cursor.fetchall()) == 1


async def test_timeout_is_retried_and_client_fault_is_terminal(
    api: httpx.AsyncClient, pool: Pool, worker: Worker, emulator: Emulator
) -> None:
    fault = response(
        "<s:Fault><faultcode>s:Client</faultcode>"
        "<faultstring>Invalid phone</faultstring></s:Fault>",
        500,
    )
    emulator.replies = [httpx.ReadTimeout("timeout"), fault]
    await api.post("/api/users/bind", json=USER)
    assert await worker.step()
    assert not await worker.step()
    await expire_retry_delay(pool)
    assert await worker.step()
    assert emulator.requests[0] == emulator.requests[1]
    await expire_retry_delay(pool)
    assert not await worker.step()
    assert (await api.get(f"/api/users/{USER['inn']}")).json()["status"] == "FAILED"
    async with pool.connection() as conn:
        cursor = await conn.execute(
            "SELECT * FROM soap_audit WHERE direction = 'INCOMING' ORDER BY id"
        )
        timeout, error = await cursor.fetchall()
    assert timeout["payload"] is None
    assert "ReadTimeout" in timeout["error_text"]
    assert error["payload"] == fault.content
    assert error["http_status"] == 500
    assert error["soap_status"] == "FAULT"
    assert error["error_text"] == "Invalid phone"


async def test_retry_with_an_active_phone_preserves_failed_binding(
    api: httpx.AsyncClient, worker: Worker, emulator: Emulator
) -> None:
    emulator.replies = [httpx.Response(400)]
    await api.post("/api/users/bind", json=USER)
    assert await worker.step()
    path = f"/api/users/{USER['inn']}"
    before = (await api.get(path)).json()
    assert before["status"] == "FAILED"

    other = {**USER, "inn": "999999999999"}
    assert (await api.post("/api/users/bind", json=other)).status_code == 202
    assert (await api.post("/api/users/bind", json=USER)).status_code == 409
    assert (await api.get(path)).json() == before
