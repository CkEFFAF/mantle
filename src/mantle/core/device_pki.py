"""X.509 credentials for devices enrolled with one Mantle instance."""

import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID, ObjectIdentifier

from .protocol import Clock
from .secrets import (
    DEVICE_CA_FILE,
    SecretError,
    check_secrets_directory,
    install_secret_file,
    prepare_secrets_directory,
    read_secret_file,
)

OWNER_OID = ObjectIdentifier("2.25.78630494940925308396220186841081203411")
CERTIFICATE_LIFETIME = timedelta(days=90)
RENEWAL_WINDOW = CERTIFICATE_LIFETIME / 3
_CA_LIFETIME = timedelta(days=3650)
_MAX_PEM = 8192
_CERTIFICATE_LABEL = b"-----BEGIN CERTIFICATE-----"


class CertificateError(ValueError):
    """A safe error for invalid device credentials."""


class CertificateAuthorityUnavailable(CertificateError):
    """The configured root cannot issue a certificate for the required lifetime."""


@dataclass(frozen=True, slots=True)
class CertificateRegistration:
    device_id: UUID
    owner_id: UUID
    public_key: bytes
    serial: str
    revoked_at: datetime | None


@dataclass(frozen=True, slots=True)
class CertificateIdentity:
    device_id: UUID
    owner_id: UUID
    public_key: bytes
    serial: str
    valid_from: datetime
    expires_at: datetime

    def require_current(self, registration: CertificateRegistration, now: datetime) -> None:
        if (
            registration.revoked_at is not None
            or registration.device_id != self.device_id
            or registration.owner_id != self.owner_id
            or registration.serial != self.serial
            or not hmac.compare_digest(registration.public_key, self.public_key)
            or not self.valid_from <= now < self.expires_at
        ):
            raise CertificateError("Device certificate is unavailable.")

    def renewal_due(self, now: datetime) -> bool:
        return self.expires_at - RENEWAL_WINDOW <= now < self.expires_at


@dataclass(frozen=True, slots=True)
class IssuedCertificate:
    identity: CertificateIdentity
    pem: bytes


def _key_usage(*, ca: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=not ca,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=ca,
        crl_sign=False,
        encipher_only=False,
        decipher_only=False,
    )


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _certificate(
    subject: x509.Name,
    issuer: x509.Name,
    key: Ed25519PublicKey,
    start: datetime,
    end: datetime,
) -> x509.CertificateBuilder:
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(end)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key), critical=False)
    )


def _new_ca(clock: Clock) -> bytes:
    private_key = Ed25519PrivateKey.generate()
    key = private_key.public_key()
    name = _name("Mantle device CA")
    now = clock.now().replace(microsecond=0)
    certificate = (
        _certificate(name, name, key, now, now + _CA_LIFETIME)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_key_usage(ca=True), critical=True)
        .sign(private_key, algorithm=None)
    )
    return private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ) + certificate.public_bytes(serialization.Encoding.PEM)


def _csr_key(pem: bytes) -> Ed25519PublicKey:
    try:
        if len(pem) > _MAX_PEM or pem.count(b"-----BEGIN ") != 1:
            raise ValueError
        request = x509.load_pem_x509_csr(pem)
        key = request.public_key()
        if not isinstance(key, Ed25519PublicKey) or not request.is_signature_valid:
            raise ValueError
    except (InvalidSignature, UnsupportedAlgorithm, ValueError):
        raise CertificateError(
            "An Ed25519 certificate request with a valid signature is required."
        ) from None
    return key


class DeviceAuthority:
    def __init__(self, key: Ed25519PrivateKey, certificate: x509.Certificate, clock: Clock) -> None:
        self._key = key
        self._certificate = certificate
        self._clock = clock

    @property
    def ca_pem(self) -> bytes:
        return self._certificate.public_bytes(serialization.Encoding.PEM)

    def issue(
        self, device_id: UUID, owner_id: UUID, public_key: bytes, csr_pem: bytes
    ) -> IssuedCertificate:
        key = _csr_key(csr_pem)
        if not hmac.compare_digest(key.public_bytes_raw(), public_key):
            raise CertificateError("Certificate request key does not match the enrollment key.")
        return self._issue(device_id, owner_id, key)

    def identify(self, certificate: x509.Certificate) -> CertificateIdentity:
        """Verify the signed leaf before checking its registration in the device store."""
        try:
            certificate.verify_directly_issued_by(self._certificate)
            identity = _identity(certificate)
        except (
            InvalidSignature,
            UnsupportedAlgorithm,
            ValueError,
            x509.DuplicateExtension,
            x509.ExtensionNotFound,
        ):
            raise CertificateError("Device certificate is invalid.") from None
        now = self._clock.now()
        if not (
            self._certificate.not_valid_before_utc <= now < self._certificate.not_valid_after_utc
            and identity.valid_from <= now < identity.expires_at
        ):
            raise CertificateError("Device certificate is unavailable.")
        return identity

    def renew(
        self, current: CertificateIdentity, registration: CertificateRegistration, csr_pem: bytes
    ) -> IssuedCertificate:
        now = self._clock.now()
        current.require_current(registration, now)
        if not current.renewal_due(now):
            raise CertificateError("The device certificate is outside its renewal window.")
        return self._issue(current.device_id, current.owner_id, _csr_key(csr_pem))

    def _issue(self, device_id: UUID, owner_id: UUID, key: Ed25519PublicKey) -> IssuedCertificate:
        now = self._clock.now().replace(microsecond=0)
        expires = now + CERTIFICATE_LIFETIME
        if (
            not self._certificate.not_valid_before_utc
            <= now
            < expires
            <= self._certificate.not_valid_after_utc
        ):
            raise CertificateAuthorityUnavailable(
                "The device CA cannot cover the certificate lifetime."
            )
        root = self._key.public_key()
        certificate = (
            _certificate(_name(str(device_id)), self._certificate.subject, key, now, expires)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(_key_usage(ca=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=True)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root), critical=False)
            .add_extension(x509.UnrecognizedExtension(OWNER_OID, owner_id.bytes), critical=False)
            .sign(self._key, algorithm=None)
        )
        return IssuedCertificate(
            _identity(certificate), certificate.public_bytes(serialization.Encoding.PEM)
        )


def _identity(certificate: x509.Certificate) -> CertificateIdentity:
    key = certificate.public_key()
    constraints = certificate.extensions.get_extension_for_class(x509.BasicConstraints).value
    usage = certificate.extensions.get_extension_for_class(x509.KeyUsage).value
    purposes = certificate.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    owner = certificate.extensions.get_extension_for_oid(OWNER_OID).value
    common_names = certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    if (
        not isinstance(key, Ed25519PublicKey)
        or constraints.ca
        or usage != _key_usage(ca=False)
        or list(purposes) != [ExtendedKeyUsageOID.CLIENT_AUTH]
        or not isinstance(owner, x509.UnrecognizedExtension)
        or len(common_names) != 1
        or certificate.not_valid_after_utc - certificate.not_valid_before_utc
        != CERTIFICATE_LIFETIME
    ):
        raise ValueError
    common_name = common_names[0].value
    if not isinstance(common_name, str):
        raise ValueError
    device_id = UUID(common_name)
    if certificate.subject != _name(str(device_id)):
        raise ValueError
    return CertificateIdentity(
        device_id=device_id,
        owner_id=UUID(bytes=owner.value),
        public_key=key.public_bytes_raw(),
        serial=format(certificate.serial_number, "x"),
        valid_from=certificate.not_valid_before_utc,
        expires_at=certificate.not_valid_after_utc,
    )


def load_device_ca(directory: Path, clock: Clock) -> DeviceAuthority:
    check_secrets_directory(directory)
    material = read_secret_file(
        directory / DEVICE_CA_FILE, max_bytes=_MAX_PEM + 1, init_command="init-device-ca"
    ).get_secret_value()
    try:
        private_pem, label, tail = material.partition(_CERTIFICATE_LABEL)
        if not label or len(material) > _MAX_PEM or material.count(b"-----BEGIN ") != 2:
            raise ValueError
        key = serialization.load_pem_private_key(private_pem, password=None)
        certificate = x509.load_pem_x509_certificate(label + tail)
        public_key = certificate.public_key()
        constraints = certificate.extensions.get_extension_for_class(x509.BasicConstraints).value
        usage = certificate.extensions.get_extension_for_class(x509.KeyUsage).value
        if (
            not isinstance(key, Ed25519PrivateKey)
            or not isinstance(public_key, Ed25519PublicKey)
            or not hmac.compare_digest(
                key.public_key().public_bytes_raw(), public_key.public_bytes_raw()
            )
            or constraints != x509.BasicConstraints(ca=True, path_length=0)
            or usage != _key_usage(ca=True)
        ):
            raise ValueError
        certificate.verify_directly_issued_by(certificate)
    except (
        InvalidSignature,
        TypeError,
        UnsupportedAlgorithm,
        ValueError,
        x509.DuplicateExtension,
        x509.ExtensionNotFound,
    ):
        raise SecretError("The device CA key file is invalid.") from None
    if not certificate.not_valid_before_utc <= clock.now() < certificate.not_valid_after_utc:
        raise SecretError("The device CA certificate is outside its validity period.")
    return DeviceAuthority(key, certificate, clock)


def init_device_ca(directory: Path, clock: Clock) -> bool:
    prepare_secrets_directory(directory)
    created = install_secret_file(directory, DEVICE_CA_FILE, lambda: _new_ca(clock))
    load_device_ca(directory, clock)
    return created
