from xml.etree import ElementTree as ET

import httpx
import pytest

from itmuse import soap


def test_bind_request_sends_one_element_per_permission() -> None:
    raw = soap.bind_request("+79990000001", ["INCOME_LIST", "TAX_PAYMENT"])
    payload = ET.fromstring(raw).find(
        "s:Body/a:SendMessageRequest/a:Message/f:PostBindPartnerWithPhoneRequest", soap.NS
    )
    assert payload is not None
    assert payload.findtext("f:Phone", namespaces=soap.NS) == "+79990000001"
    assert [p.text for p in payload.findall("f:Permissions", soap.NS)] == [
        "INCOME_LIST",
        "TAX_PAYMENT",
    ]


def test_soap_missing_an_application_id() -> None:
    xml = f"""
    <soap:Envelope xmlns:soap="{soap.SOAP}">
        <soap:Body>
            <GetMessageResponse xmlns="{soap.ASYNC}">
                <ProcessingStatus>COMPLETED</ProcessingStatus>
                <Message>
                    <PostBindPartnerWithPhoneResponse xmlns="{soap.PARTNER}"/>
                </Message>
            </GetMessageResponse>
        </soap:Body>
    </soap:Envelope>"""
    with pytest.raises(soap.SoapError, match="Missing f:Id"):
        soap.parse_response(httpx.Response(200, content=xml))
