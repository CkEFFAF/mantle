from base64 import b64encode
from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding
from mantle_protocol import inventory_digest

from mantle.core.device_pki import init_device_ca, load_device_ca
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.fabric.enrollment import DeviceEnrollmentRequest, EnrollmentService
from mantle.substrate.devices_fakes import InMemoryDeviceRegistry
from mantle.substrate.devices_protocol import EnrollmentHints
from mantle.substrate.events_fakes import InMemoryEventLog


async def test_enrollment_service_rejects_invalid_inputs_without_consuming_token(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    owner = UUID(int=1410)
    tenant = TenantContext(owner)
    init_device_ca(tmp_path, clock)
    certs = load_device_ca(tmp_path, clock)
    store = InMemoryDeviceRegistry(InMemoryEventLog(clock), active_users={owner})
    ids = iter(UUID(int=value) for value in range(1420, 1430))
    service = EnrollmentService(
        store,
        certs,
        clock,
        lambda: next(ids),
        public_url="https://example.test",
        device_endpoint="wss://example.test:8443/device/v4",
    )
    with pytest.raises(MantleError) as lifetime:
        await service.issue(tenant, EnrollmentHints(), 1441)
    assert lifetime.value.code == ErrorCode.VALIDATION_FAILED
    issued = await service.issue(tenant, EnrollmentHints(labels=("lab",)), 15)
    key = Ed25519PrivateKey.generate()
    csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, None)
    draft = DeviceEnrollmentRequest(
        issued.token,
        b64encode(key.public_key().public_bytes_raw()).decode("ascii"),
        csr.public_bytes(Encoding.PEM).decode("ascii"),
        {},
        ("storage",),
        "0.1.0",
        (4,),
    )
    for changed, code in (
        (replace(draft, token="invalid"), ErrorCode.NOT_FOUND),
        (replace(draft, via=UUID(int=108)), ErrorCode.NOT_FOUND),
        (replace(draft, public_key="!"), ErrorCode.VALIDATION_FAILED),
        (replace(draft, csr="not a CSR"), ErrorCode.VALIDATION_FAILED),
        (replace(draft, protocol_versions=(3,)), ErrorCode.VALIDATION_FAILED),
        (replace(draft, inventory={"storage": {}}), ErrorCode.VALIDATION_FAILED),
    ):
        with pytest.raises(MantleError) as refused:
            await service.enroll(changed)
        assert refused.value.code == code
    enrolled = await service.enroll(draft)
    identity = certs.identify(
        x509.load_pem_x509_certificate(enrolled.certificate_pem.encode("ascii"))
    )
    assert identity.owner_id == owner and identity.device_id == enrolled.device_id
    with pytest.raises(MantleError) as replay:
        await service.enroll(draft)
    assert replay.value.code == ErrorCode.NOT_FOUND


def test_inventory_hash_canonicalizes_nested_fields_and_exclusion_order() -> None:
    first = inventory_digest({"system": {"name": "fixture", "cores": 5}}, ("storage", "network"))
    assert first == inventory_digest(
        {"system": {"cores": 5, "name": "fixture"}}, ("network", "storage")
    )
    assert first != inventory_digest({"system": {"cores": 5, "name": "fixture"}}, ("network",))
    with pytest.raises(ValueError, match="maximum size"):
        inventory_digest({"system": {"name": "x" * (256 * 1024)}}, ())
