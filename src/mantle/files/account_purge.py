"""Finish account deletions whose waiting period is over."""

import logging

from mantle.core.protocol import Clock
from mantle.substrate.auth_protocol import AccountClosureStore

from .objects import BlobStore

_LOGGER = logging.getLogger(__name__)


async def purge_accounts(store: AccountClosureStore, objects: BlobStore, clock: Clock) -> int:
    """Files go first: while the rows exist a failed run can find them again and continue."""
    done = 0
    for user_id in await store.due(clock.now()):
        try:
            for sha in await store.close(user_id, clock.now()):
                await objects.delete(user_id, sha)
            await store.purge(user_id, clock.now())
        except Exception as error:
            # One account must not hold up the others or the rest of this maintenance job.
            _LOGGER.error("Account deletion will be retried (%s)", type(error).__name__)
            continue
        done += 1
        _LOGGER.info("Account deleted after its waiting period")
    return done
