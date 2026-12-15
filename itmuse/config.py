import os

DEFAULT_DATABASE_URL = "postgresql://admin:admin@127.0.0.1:55432/partners"


def database_url() -> str:
    return os.getenv("DATABASE_URL", "").strip() or DEFAULT_DATABASE_URL


def fns_soap_url() -> str:
    value = os.getenv("FNS_SOAP_URL", "").strip()
    if not value:
        raise RuntimeError("Set FNS_SOAP_URL to the FNS emulator endpoint")
    return value
