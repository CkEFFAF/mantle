"""The owner's own Cloudflare account as the model behind semantic search (m02 §4.6)."""

import logging
from uuid import UUID

import httpx2

from mantle.auth.credential_cipher import CredentialCipher, CredentialDecryptionError
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.models.embedding import CloudflareEmbedder, Embedder, ModelName
from mantle.substrate.providers_protocol import AccountNotFound, ProviderAccount, ProviderStore

_LOGGER = logging.getLogger(__name__)


def can_embed(account: ProviderAccount) -> bool:
    return (
        account.kind == "user"
        and account.adapter == "cloudflare"
        and account.status != "invalid"
        and not account.allowed.get("bots")
        and not account.allowed.get("projects")
    )


class OwnerEmbeddings:
    """Finds the account a tenant connected for embeddings; nobody else's is ever used."""

    def __init__(
        self,
        providers: ProviderStore,
        cipher: CredentialCipher,
        clock: Clock,
        model: ModelName,
        client: httpx2.AsyncClient,
    ) -> None:
        self._providers = providers
        self._cipher = cipher
        self._clock = clock
        self._model = model
        self._client = client

    async def find(self, ctx: TenantContext) -> tuple[UUID, Embedder] | None:
        account = next((a for a in await self._providers.list_accounts(ctx) if can_embed(a)), None)
        if account is None:
            return None
        try:
            account, sealed = await self._providers.credential(ctx, account.id)
            key = self._cipher.decrypt(account.id, sealed.ciphertext, sealed.kid).decode()
        except (AccountNotFound, CredentialDecryptionError):
            _LOGGER.warning("The embedding account's credential is unavailable")
            return None
        return account.id, CloudflareEmbedder(
            account.base_url or "", key, self._client, self._model
        )

    async def reject(self, ctx: TenantContext, account_id: UUID) -> None:
        """The provider refused the token: show it, and stop asking until it is replaced."""
        try:
            await self._providers.set_status(ctx, account_id, "invalid", self._clock.now())
        except AccountNotFound:
            return
