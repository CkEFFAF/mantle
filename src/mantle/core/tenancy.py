from dataclasses import dataclass
from uuid import UUID

# Rows owned by the instance use this owner id, so tenant filters always compare owner_id.
GLOBAL_OWNER_ID = UUID(int=0)


@dataclass(frozen=True, slots=True)
class TenantContext:
    user_id: UUID
    group_ids: tuple[UUID, ...] = ()
