from __future__ import annotations

import logging
import os
from pathlib import Path

import uvicorn
from cryptography import x509

from fr_core.observability.metrics import record_certificate_expiry
from fr_core.settings import get_settings
from fr_ingest.guard import is_this_computer


def main() -> None:
    host = os.getenv("INGEST_HOST", "0.0.0.0")
    port = int(os.getenv("INGEST_PORT", "8000"))
    settings = get_settings()
    if not is_this_computer(host) and (problems := settings.production_problems()):
        logging.getLogger("fr_ingest").warning(
            "Other devices on the network can reach this API, and it is not safe for that: %s. "
            "Set INGEST_HOST=127.0.0.1 to allow only this computer.", "; ".join(problems),
        )
    https = {}
    if settings.ingest_tls_cert_file:
        certificate = x509.load_pem_x509_certificate(Path(settings.ingest_tls_cert_file).read_bytes())
        record_certificate_expiry(certificate.not_valid_after_utc.timestamp())
        https = {"ssl_certfile": settings.ingest_tls_cert_file, "ssl_keyfile": settings.ingest_tls_key_file}
    uvicorn.run("fr_ingest.app:app", host=host, port=port, reload=False, **https)


if __name__ == "__main__":
    main()
