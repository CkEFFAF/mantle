import smtplib
import ssl
from email.message import EmailMessage
from unittest.mock import Mock

import pytest
from pydantic import SecretStr, ValidationError

from mantle.auth.fakes import RecordingMailer
from mantle.auth.mail import MailDeliveryError, MailMessage, configure_mailer
from mantle.core.settings import Settings, SmtpSecurity

SENDER = "mantle@example.test"
RECIPIENT = "account@example.test"
SYNTHETIC_MESSAGE = "Open the verification page with your one-time link."


def test_smtp_is_optional() -> None:
    assert configure_mailer(Settings(_env_file=None)) is None


@pytest.mark.parametrize(
    "environment",
    [
        {"MANTLE_SMTP_FROM": SENDER},
        {"MANTLE_SMTP_HOST": "smtp.example.test"},
        {
            "MANTLE_SMTP_HOST": "smtp.example.test",
            "MANTLE_SMTP_FROM": SENDER,
            "MANTLE_SMTP_PASSWORD": "synthetic-example",
        },
        {
            "MANTLE_SMTP_HOST": "smtp.example.test",
            "MANTLE_SMTP_FROM": SENDER,
            "MANTLE_SMTP_SECURITY": "plain",
        },
        {
            "MANTLE_SMTP_HOST": "mailpit",
            "MANTLE_SMTP_FROM": SENDER,
            "MANTLE_SMTP_SECURITY": "plain",
            "MANTLE_SMTP_USERNAME": "sender",
            "MANTLE_SMTP_PASSWORD": "synthetic-example",
        },
    ],
)
def test_mail_settings_fail_closed(
    environment: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError) as failure:
        Settings(_env_file=None)
    assert "synthetic-example" not in str(failure.value)


@pytest.mark.parametrize(
    ("security", "host", "port", "actions"),
    [
        ("starttls", "smtp.example.test", 587, ["starttls", "login"]),
        ("tls", "smtp.example.test", 465, ["login"]),
        ("plain", "mailpit", 1025, []),
    ],
)
async def test_smtp_relay_security_and_envelope(
    security: SmtpSecurity,
    host: str,
    port: int,
    actions: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Mock()
    open_smtp = Mock(return_value=client)
    open_tls = Mock(return_value=client)
    monkeypatch.setattr(smtplib, "SMTP", open_smtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", open_tls)
    mailer = configure_mailer(
        Settings(
            smtp_host=host,
            smtp_from=SENDER,
            smtp_security=security,
            smtp_username=SecretStr("synthetic-username") if actions else None,
            smtp_password=SecretStr("synthetic-credential") if actions else None,
        )
    )
    assert mailer is not None
    await mailer.send(MailMessage(RECIPIENT, "Verify your account", SYNTHETIC_MESSAGE))
    constructor = open_tls if security == "tls" else open_smtp
    unused_constructor = open_smtp if security == "tls" else open_tls
    assert constructor.call_args.args == (host, port)
    assert constructor.call_args.kwargs["timeout"] == 10
    unused_constructor.assert_not_called()
    assert [call[0] for call in client.method_calls] == [*actions, "send_message", "quit", "close"]
    if actions:
        client.login.assert_called_once_with("synthetic-username", "synthetic-credential")
        context = (
            constructor.call_args.kwargs["context"]
            if security == "tls"
            else client.starttls.call_args.kwargs["context"]
        )
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname
    envelope: EmailMessage = client.send_message.call_args.args[0]
    assert client.send_message.call_args.kwargs == {"from_addr": SENDER, "to_addrs": [RECIPIENT]}
    assert envelope["From"] == SENDER
    assert envelope["To"] == RECIPIENT
    assert envelope["Subject"] == "Verify your account"
    assert envelope.get_content_type() == "text/plain"
    assert envelope.get_content() == f"{SYNTHETIC_MESSAGE}\n"


async def test_starttls_failure_never_sends_secrets_or_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Mock()
    client.starttls.side_effect = smtplib.SMTPNotSupportedError("synthetic private response")
    monkeypatch.setattr(smtplib, "SMTP", Mock(return_value=client))
    mailer = configure_mailer(
        Settings(
            smtp_host="smtp.example.test",
            smtp_from=SENDER,
            smtp_username=SecretStr("synthetic-username"),
            smtp_password=SecretStr("synthetic-credential"),
        )
    )
    assert mailer is not None
    with pytest.raises(MailDeliveryError) as failure:
        await mailer.send(MailMessage(RECIPIENT, "Verify your account", SYNTHETIC_MESSAGE))
    assert failure.value.__suppress_context__
    assert "synthetic private response" not in str(failure.value)
    client.login.assert_not_called()
    client.send_message.assert_not_called()
    client.close.assert_called_once_with()


async def test_failed_authentication_hides_smtp_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Mock()
    client.login.side_effect = smtplib.SMTPAuthenticationError(535, b"synthetic account details")
    monkeypatch.setattr(smtplib, "SMTP_SSL", Mock(return_value=client))
    mailer = configure_mailer(
        Settings(
            smtp_host="smtp.example.test",
            smtp_from=SENDER,
            smtp_security="tls",
            smtp_username=SecretStr("synthetic-username"),
            smtp_password=SecretStr("synthetic-credential"),
        )
    )
    assert mailer is not None
    with pytest.raises(MailDeliveryError) as failure:
        await mailer.send(MailMessage(RECIPIENT, "Verify your account", SYNTHETIC_MESSAGE))
    assert "synthetic account details" not in str(failure.value)
    client.send_message.assert_not_called()
    client.close.assert_called_once_with()


async def test_accepted_mail_is_successful_even_if_quit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Mock()
    client.quit.side_effect = smtplib.SMTPServerDisconnected("synthetic close failure")
    monkeypatch.setattr(smtplib, "SMTP", Mock(return_value=client))
    mailer = configure_mailer(
        Settings(smtp_host="mailpit", smtp_from=SENDER, smtp_security="plain")
    )
    assert mailer is not None
    await mailer.send(MailMessage(RECIPIENT, "Verify your account", SYNTHETIC_MESSAGE))
    client.send_message.assert_called_once()
    client.close.assert_called_once_with()


async def test_recording_mailer_exposes_captured_messages_to_tests() -> None:
    mailer = RecordingMailer()
    message = MailMessage(RECIPIENT, "Verify your account", SYNTHETIC_MESSAGE)
    await mailer.send(message)
    assert mailer.messages == (message,)
    assert RECIPIENT not in repr(message)
    assert SYNTHETIC_MESSAGE not in repr(message)


@pytest.mark.parametrize(
    ("address", "subject"),
    [
        (RECIPIENT, "Verify\r\nBcc: other@example.test"),
        ("a@example.test, b@example.test", "Verify"),
        (f"{RECIPIENT}\r\nBcc: other@example.test", "Verify"),
    ],
)
def test_mail_requires_one_address_and_header_safe_subject(address: str, subject: str) -> None:
    with pytest.raises(ValueError) as failure:
        MailMessage(address, subject, SYNTHETIC_MESSAGE)
    assert "example.test" not in str(failure.value)
