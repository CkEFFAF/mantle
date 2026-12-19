import pytest

from mantle.substrate.protocol import validate_scope_limit


def test_scope_store_accepts_a_full_page_plus_lookahead() -> None:
    # GET /v1/scopes?limit=200 asks the store for 201 rows to detect the next page.
    validate_scope_limit(200)
    validate_scope_limit(201)


@pytest.mark.parametrize("limit", [0, 202])
def test_scope_store_rejects_out_of_range_limits(limit: int) -> None:
    with pytest.raises(ValueError):
        validate_scope_limit(limit)
