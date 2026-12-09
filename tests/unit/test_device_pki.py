import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from mantle.core.device_pki import (
    CERTIFICATE_LIFETIME,
    OWNER_OID,
    RENEWAL_WINDOW,
    CertificateError,
    CertificateRegistration,
    DeviceAuthority,
    init_device_ca,
    load_device_ca,
)
from mantle.core.fakes import FakeClock
from mantle.core.secrets import DEVICE_CA_FILE, SecretError

DEVICE = UUID(int=350)
OWNER = UUID(int=351)


@pytest.fixture
def ca(tmp_path: Path) -> tuple[DeviceAuthority, FakeClock]:
    clock = FakeClock()
    init_device_ca(tmp_path, clock)
    return load_device_ca(tmp_path, clock), clock


def _csr(key: Ed25519PrivateKey) -> x509.CertificateSigningRequest:
    return (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "fixture label")]))
        .add_extension(x509.BasicConstraints(ca=True, path_length=5), critical=True)
        .sign(key, algorithm=None)
    )


def test_initialization_keeps_one_complete_root(tmp_path: Path) -> None:
    clock = FakeClock()

    def install(_: int) -> bool:
        return init_device_ca(tmp_path, clock)

    with ThreadPoolExecutor(max_workers=4) as workers:
        assert sum(workers.map(install, range(8))) == 1
    original = (tmp_path / DEVICE_CA_FILE).read_bytes()
    assert not init_device_ca(tmp_path, clock)
    assert list(tmp_path.iterdir()) == [tmp_path / DEVICE_CA_FILE]
    assert (tmp_path / DEVICE_CA_FILE).read_bytes() == original
    published = load_device_ca(tmp_path, clock).ca_pem
    assert b"PRIVATE KEY" not in published
    root = x509.load_pem_x509_certificate(published)
    root.verify_directly_issued_by(root)
    assert root.extensions.get_extension_for_class(x509.BasicConstraints).value.path_length == 0


def test_invalid_root_fails_closed_without_replacement(tmp_path: Path) -> None:
    clock = FakeClock()
    path = tmp_path / DEVICE_CA_FILE
    init_device_ca(tmp_path, clock)
    path.write_bytes(b"incomplete fixture")
    with pytest.raises(SecretError, match="CA key file is invalid"):
        init_device_ca(tmp_path, clock)
    assert path.read_bytes() == b"incomplete fixture"


def test_issuance_derives_identity_and_client_usage_from_the_registration(
    ca: tuple[DeviceAuthority, FakeClock],
) -> None:
    authority, clock = ca
    key = Ed25519PrivateKey.generate()
    raw_key = key.public_key().public_bytes_raw()
    issued = authority.issue(DEVICE, OWNER, raw_key, _csr(key).public_bytes(Encoding.PEM))
    leaf = x509.load_pem_x509_certificate(issued.pem)
    assert leaf.subject.rfc4514_string() == f"CN={DEVICE}"
    assert leaf.extensions.get_extension_for_oid(OWNER_OID).value.value == OWNER.bytes
    assert not leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    assert list(leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value) == [
        ExtendedKeyUsageOID.CLIENT_AUTH
    ]
    assert authority.identify(leaf) == issued.identity
    assert issued.identity.expires_at == clock.now() + CERTIFICATE_LIFETIME
    row = CertificateRegistration(DEVICE, OWNER, raw_key, issued.identity.serial, None)
    issued.identity.require_current(row, clock.now())
    for changed in (
        replace(row, revoked_at=clock.now()),
        replace(row, serial="unregistered"),
        replace(row, owner_id=UUID(int=352)),
        replace(row, device_id=UUID(int=353)),
        replace(row, public_key=b"\0" * 32),
    ):
        with pytest.raises(CertificateError, match="unavailable"):
            issued.identity.require_current(changed, clock.now())


def test_issuance_checks_proof_of_possession_and_key_binding(
    ca: tuple[DeviceAuthority, FakeClock],
) -> None:
    authority, _ = ca
    key = Ed25519PrivateKey.generate()
    request = _csr(key)
    raw_key = key.public_key().public_bytes_raw()
    with pytest.raises(CertificateError, match="enrollment key"):
        authority.issue(DEVICE, OWNER, b"\0" * 32, request.public_bytes(Encoding.PEM))
    der = bytearray(request.public_bytes(Encoding.DER))
    der[-1] ^= 1
    modified = (
        b"-----BEGIN CERTIFICATE REQUEST-----\n"
        + base64.encodebytes(der)
        + b"-----END CERTIFICATE REQUEST-----\n"
    )
    with pytest.raises(CertificateError, match="valid signature"):
        authority.issue(DEVICE, OWNER, raw_key, modified)


def test_renewal_requires_current_serial_and_allows_key_rotation(
    ca: tuple[DeviceAuthority, FakeClock],
) -> None:
    authority, clock = ca
    key = Ed25519PrivateKey.generate()
    public_key = key.public_key().public_bytes_raw()
    original = authority.issue(DEVICE, OWNER, public_key, _csr(key).public_bytes(Encoding.PEM))
    current = original.identity
    registered = CertificateRegistration(DEVICE, OWNER, public_key, current.serial, None)
    next_key = Ed25519PrivateKey.generate()
    next_request = _csr(next_key).public_bytes(Encoding.PEM)
    clock.advance(CERTIFICATE_LIFETIME - RENEWAL_WINDOW - timedelta(seconds=1))
    with pytest.raises(CertificateError, match="renewal window"):
        authority.renew(current, registered, next_request)
    clock.advance(timedelta(seconds=1))
    with pytest.raises(CertificateError, match="unavailable"):
        authority.renew(current, replace(registered, revoked_at=clock.now()), next_request)
    renewed = authority.renew(current, registered, next_request)
    assert renewed.identity.serial != current.serial
    assert renewed.identity.public_key == next_key.public_key().public_bytes_raw()
    assert renewed.identity.device_id == DEVICE and renewed.identity.owner_id == OWNER
    installed = replace(
        registered, public_key=renewed.identity.public_key, serial=renewed.identity.serial
    )
    renewed.identity.require_current(installed, clock.now())
    with pytest.raises(CertificateError, match="unavailable"):
        current.require_current(installed, clock.now())
    clock.advance(RENEWAL_WINDOW)
    with pytest.raises(CertificateError, match="unavailable"):
        authority.identify(x509.load_pem_x509_certificate(original.pem))


def test_leaf_is_rejected_by_a_different_instance(
    ca: tuple[DeviceAuthority, FakeClock], tmp_path: Path
) -> None:
    authority, clock = ca
    key = Ed25519PrivateKey.generate()
    issued = authority.issue(
        DEVICE, OWNER, key.public_key().public_bytes_raw(), _csr(key).public_bytes(Encoding.PEM)
    )
    other = tmp_path / "other-instance"
    init_device_ca(other, clock)
    with pytest.raises(CertificateError, match="invalid"):
        load_device_ca(other, clock).identify(x509.load_pem_x509_certificate(issued.pem))
