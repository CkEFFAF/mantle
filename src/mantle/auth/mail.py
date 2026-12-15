"""Delivery boundary for authentication mail."""

import asyncio
import smtplib
import socket
import ssl
from contextlib import suppress
from dataclasses import dataclass, field
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from threading import Event
from typing import Protocol

from mantle.core.settings import Settings

_DEFAULT_PORTS = {"starttls": 587, "tls": 465, "plain": 1025}


def _mailbox(value: str) -> Address:
    try:
        address = Address(addr_spec=value)
    except (ValueError, MessageError):
        raise ValueError("Expected a single email address") from None
    if not address.username or not address.domain:
        raise ValueError("Expected a single email address")
    return address


@dataclass(frozen=True, slots=True)
class MailMessage:
    recipient: str = field(repr=False)
    subject: str = field(repr=False)
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        _mailbox(self.recipient)
        if not self.subject or any(ord(char) < 32 or ord(char) == 127 for char in self.subject):
            raise ValueError("Invalid mail subject")


class Mailer(Protocol):
    async def send(self, message: MailMessage) -> None:
        """Hand a single plain text message to the configured mail service."""


class MailDeliveryError(RuntimeError):
    """The configured service did not confirm message acceptance."""


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        host = settings.smtp_host
        sender = settings.smtp_from
        if host is None or sender is None:
            raise ValueError("SMTP requires a host and sender")
        self._host = host
        self._sender = _mailbox(sender)
        self._security = settings.smtp_security
        self._port = settings.smtp_port or _DEFAULT_PORTS[self._security]
        self._timeout = settings.smtp_timeout
        self._username = settings.smtp_username
        self._password = settings.smtp_password

    async def send(self, message: MailMessage) -> None:
        recipient = _mailbox(message.recipient)
        envelope = EmailMessage(policy=SMTP)
        envelope["From"] = self._sender
        envelope["To"] = recipient
        envelope["Subject"] = message.subject
        envelope.set_content(message.text)
        cancelled = Event()
        active: list[smtplib.SMTP] = []
        try:
            await asyncio.to_thread(self._deliver, envelope, recipient.addr_spec, cancelled, active)
        except asyncio.CancelledError:
            # A timed-out DNS lookup / greeting must never proceed to sending.
            cancelled.set()
            for client in active:
                sock = client.sock
                if sock:
                    with suppress(OSError):
                        sock.shutdown(socket.SHUT_RDWR)
            raise

    def _deliver(
        self, message: EmailMessage, recipient: str, cancelled: Event, active: list[smtplib.SMTP]
    ) -> None:
        try:
            if self._security == "tls":
                client: smtplib.SMTP = smtplib.SMTP_SSL(
                    self._host,
                    self._port,
                    timeout=self._timeout,
                    context=ssl.create_default_context(),
                )
            else:
                client = smtplib.SMTP(self._host, self._port, timeout=self._timeout)
            try:
                active.append(client)
                if cancelled.is_set():
                    return
                if self._security == "starttls":
                    client.starttls(context=ssl.create_default_context())
                if self._username is not None and self._password is not None:
                    client.login(
                        self._username.get_secret_value(), self._password.get_secret_value()
                    )
                if cancelled.is_set():
                    return
                client.send_message(message, from_addr=self._sender.addr_spec, to_addrs=[recipient])
                # A failed QUIT does not undo a message that the relay already accepted.
                with suppress(OSError):
                    client.quit()
            finally:
                with suppress(OSError):
                    client.close()
        except OSError:
            # SMTP exceptions can contain addresses, credentials and remote response text.
            raise MailDeliveryError("The mail service did not confirm message acceptance") from None


def configure_mailer(settings: Settings) -> Mailer | None:
    """None preserves the auth service's administrator approval and reset fallback."""
    return None if settings.smtp_host is None else SmtpMailer(settings)
