"""Observe only existing, owner-bound relay sessions. Never open a transport."""

import asyncio
import logging
from datetime import datetime, timedelta
from itertools import batched
from uuid import UUID

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource
from mantle.fabric.links import DeviceLinks, DeviceUnavailable, RoutedDevice, TransferRate
from mantle.substrate.paths_protocol import LinkConflict, LinkMissing, PathStore

_LOG = logging.getLogger(__name__)


class PathSampler:
    def __init__(
        self, links: DeviceLinks, clock: Clock, ids: IdSource, locks: list[asyncio.Lock]
    ) -> None:
        self._links = links
        self._clock = clock
        self._ids = ids
        self._locks = locks
        self._checked: dict[UUID, datetime] = {}

    async def tick(self, store: PathStore) -> None:
        for samples in batched(self._links.rates(), 8):
            await asyncio.gather(*(self._flush(store, s) for s in samples))
        targets = self._links.routed()
        live = {d.connection for d in targets}
        self._checked = {key: ts for key, ts in self._checked.items() if key in live}
        now = self._clock.now()
        due = []
        for d in targets:
            previous = self._checked.get(d.connection)
            period = timedelta(minutes=1 if d.busy else 5)
            if previous is None or now - previous >= period:
                due.append(d)
        for batch in batched(due, 8):
            await asyncio.gather(*(self._sample(store, d) for d in batch))

    async def _flush(self, store: PathStore, sample: TransferRate) -> None:
        try:
            async with self._locks[sample.link.int % len(self._locks)]:
                ctx = background_principal(sample.owner).tenant()
                await store.rate(ctx, sample.link, sample.target, sample.probed_at, sample.mbps)
                self._links.collected(sample)
        except Exception as error:  # noqa: BLE001 - retry without blocking the other links.
            _LOG.warning("Relay rate storage failed (%s)", type(error).__name__)

    async def _sample(self, store: PathStore, d: RoutedDevice) -> None:
        try:
            async with self._locks[d.link.int % len(self._locks)]:
                ctx = background_principal(d.owner).tenant()
                row = next((item for item in await store.links(ctx) if item.id == d.link), None)
                if row is None or row.to_device != d.target or row.kind != "ssh":
                    self._checked[d.connection] = self._clock.now()
                    return
                features = self._links.online(d.owner, row.from_device)
                source = self._links.connection(d.owner, row.from_device)
                if source is None or not features or "relay.v1" not in features:
                    return
                started = self._clock.now()
                try:
                    response = await self._links.invoke(
                        d.owner,
                        row.from_device,
                        "relay.probe",
                        {"link": str(row.id), "alias": row.alias, "target": str(d.target)},
                        run_id=self._ids(),
                        timeout_s=5,
                    )
                    if (
                        not response.ok
                        or not isinstance(response.data, dict)
                        or response.data.get("active") is not True
                    ):
                        raise DeviceUnavailable("Relay inactive")
                    rtt = await self._links.route_rtt(d)
                except (TimeoutError, DeviceUnavailable):
                    await store.probe(ctx, row.id, d.target, "unavailable", started, None)
                else:
                    if self._links.connection(d.owner, row.from_device) != source:
                        return
                    await store.probe(ctx, row.id, d.target, "online", started, rtt, d.mbps)
                    if not self._links.confirm(d, row.from_device, source, started):
                        return
                self._checked[d.connection] = started
        except (LinkMissing, LinkConflict):
            # Another gateway or the owner replaced the sample or removed the link.
            return
        except Exception as error:  # noqa: BLE001 - keep unrelated relay samples running.
            _LOG.warning("Relay observation failed (%s)", type(error).__name__)
