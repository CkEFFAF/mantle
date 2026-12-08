from uuid import UUID

import pytest

from mantle.core.tenancy import GLOBAL_OWNER_ID
from mantle.substrate.protocol import Owner


def test_owner_factories_distinguish_tenant_types() -> None:
    tenant_id = UUID("01937fc9-2900-7000-8000-000000000001")

    user = Owner.user(tenant_id)
    group = Owner.group(tenant_id)
    instance = Owner.global_()

    assert (user.kind, user.id) == ("user", tenant_id)
    assert (group.kind, group.id) == ("group", tenant_id)
    assert (instance.kind, instance.id) == ("global", GLOBAL_OWNER_ID)
    assert len({user, group, instance}) == 3


def test_owner_rejects_global_rows_with_non_nil_ids() -> None:
    with pytest.raises(ValueError, match="nil UUID"):
        Owner("global", UUID(int=1))
