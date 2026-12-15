from dataclasses import dataclass
from typing import Literal
from xml.etree import ElementTree as ET

import httpx
from pydantic import TypeAdapter, ValidationError

from .models import Permission

_permissions_adapter = TypeAdapter(tuple[Permission, ...])

SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
ASYNC = "urn://x-artefacts-gnivc-ru/inplat/servin/OpenApiAsyncMessageConsumerService/types/1.0"
PARTNER = "urn://x-artefacts-gnivc-ru/ais3/SMZ/SmzPartnersIntegrationService/types/1.0"
NS = {"s": SOAP, "a": ASYNC, "f": PARTNER}
for prefix, namespace in NS.items():
    ET.register_namespace(prefix, namespace)


def envelope(operation: ET.Element) -> bytes:
    root = ET.Element(f"{{{SOAP}}}Envelope")
    ET.SubElement(root, f"{{{SOAP}}}Body").append(operation)
    xml: bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return xml


def send_message(payload: ET.Element) -> bytes:
    request = ET.Element(f"{{{ASYNC}}}SendMessageRequest")
    ET.SubElement(request, f"{{{ASYNC}}}Message").append(payload)
    return envelope(request)


def bind_request(phone: str, permissions: list[Permission]) -> bytes:
    payload = ET.Element(f"{{{PARTNER}}}PostBindPartnerWithPhoneRequest")
    ET.SubElement(payload, f"{{{PARTNER}}}Phone").text = phone
    for permission in permissions:
        ET.SubElement(payload, f"{{{PARTNER}}}Permissions").text = permission
    return send_message(payload)


def status_request(application_id: str) -> bytes:
    payload = ET.Element(f"{{{PARTNER}}}GetBindPartnerStatusRequest")
    ET.SubElement(payload, f"{{{PARTNER}}}Id").text = application_id
    return send_message(payload)


def message_request(message_id: str) -> bytes:
    request = ET.Element(f"{{{ASYNC}}}GetMessageRequest")
    ET.SubElement(request, f"{{{ASYNC}}}MessageId").text = message_id
    return envelope(request)


@dataclass(frozen=True)
class Reply:
    status: Literal["ACCEPTED", "PROCESSING", "IN_PROGRESS", "COMPLETED", "FAILED"]
    message_id: str | None = None
    application_id: str | None = None
    inn: str | None = None
    permissions: tuple[Permission, ...] = ()


class SoapError(Exception):
    def __init__(self, message: str, *, retryable: bool = False, status: str = "ERROR"):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


def required(node: ET.Element, path: str) -> str:
    value = node.findtext(path, namespaces=NS)
    if not value or not value.strip():
        raise SoapError(f"Missing {path} in SOAP response")
    return value.strip()


def parse_status(node: ET.Element) -> Reply:
    result = required(node, "f:Result")
    if result == "FAILED":
        return Reply("FAILED")
    if result == "IN_PROGRESS":
        return Reply("IN_PROGRESS")
    if result != "COMPLETED":
        raise SoapError(f"Unexpected binding result: {result}")
    values = [(p.text or "").strip() for p in node.findall("f:Permissions", NS)]
    try:
        permissions = _permissions_adapter.validate_python(values)
    except ValidationError as exc:
        raise SoapError("Invalid permission in SOAP response") from exc
    return Reply("COMPLETED", inn=required(node, "f:Inn"), permissions=permissions)


def parse_message(message: ET.Element) -> Reply:
    processing = required(message, "a:ProcessingStatus")
    if processing in {"PENDING", "IN_PROGRESS", "PROCESSING"}:
        return Reply("PROCESSING")
    if processing != "COMPLETED":
        raise SoapError(f"Message processing returned {processing}", status=processing)

    created = message.find("a:Message/f:PostBindPartnerWithPhoneResponse", NS)
    if created is not None:
        return Reply("COMPLETED", application_id=required(created, "f:Id"))
    status = message.find("a:Message/f:GetBindPartnerStatusResponse", NS)
    if status is not None:
        return parse_status(status)
    raise SoapError("Missing message result")


def parse_response(response: httpx.Response) -> Reply:
    try:
        body = ET.fromstring(response.content).find("s:Body", NS)
    except (ET.ParseError, LookupError, ValueError):
        body = None

    fault = body.find("s:Fault", NS) if body is not None else None
    if fault is not None:
        code = fault.findtext("faultcode") or ""
        raise SoapError(
            fault.findtext("faultstring") or "SOAP Fault",
            retryable=code.endswith("Server"),
            status="FAULT",
        )
    if not response.is_success:
        raise SoapError(
            f"HTTP {response.status_code}",
            retryable=response.is_server_error or response.status_code in {408, 429},
        )
    if body is None:
        raise SoapError("Invalid SOAP envelope")

    sent = body.find("a:SendMessageResponse", NS)
    if sent is not None:
        return Reply("ACCEPTED", message_id=required(sent, "a:MessageId"))

    message = body.find("a:GetMessageResponse", NS)
    if message is not None:
        return parse_message(message)
    raise SoapError("Unexpected SOAP response")


@dataclass(frozen=True)
class CallResult:
    payload: bytes | None
    http_status: int | None
    result: Reply | SoapError


async def call(client: httpx.AsyncClient, url: str, payload: bytes) -> CallResult:
    try:
        response = await client.post(
            url, content=payload, headers={"Content-Type": "text/xml; charset=utf-8"}
        )
    except httpx.RequestError as exc:
        error = SoapError(f"{type(exc).__name__}: {exc}", retryable=True)
        return CallResult(None, None, error)

    try:
        result = parse_response(response)
    except SoapError as exc:
        return CallResult(response.content, response.status_code, exc)
    return CallResult(response.content, response.status_code, result)
