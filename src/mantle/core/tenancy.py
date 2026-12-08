from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class TenantContext:
    user_id: UUID
    group_ids: tuple[UUID, ...] = ()
