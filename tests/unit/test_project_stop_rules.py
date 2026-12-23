"""A stop rule cannot become global because a selector or the project is wrong."""

from uuid import UUID

import pytest

from mantle.substrate.research_rules_protocol import InvalidRule, StopRule, check_rule
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import OTHER, SCOPE

RULE = {"op": "nonfinite", "metric": "loss"}


async def test_empty_project_rule_can_be_switched_and_version_is_mandatory(api):
    api.browser()
    client = api.client
    created = await client.post("stop-rules", json={"scope": SCOPE, "rule": RULE, "enabled": False})
    assert created.status_code == 201
    path = "stop-rules/" + created.json()["id"]
    update = {"version": 1, "enabled": True}
    api.browser(OTHER)
    assert (await client.patch(path, json=update)).status_code == 404
    api.token("experiments.write")
    assert (await client.patch(path, json=update)).status_code == 401
    api.browser()
    assert (await client.patch(path, json={"enabled": True})).status_code == 422
    updated = await client.patch(path, json=update)
    assert updated.status_code == 200
    assert updated.json()["enabled"] is True and updated.json()["version"] == 2
    assert (await client.patch(path, json={"version": 1, "enabled": False})).status_code == 409
    assert (await client.get("stop-rules/all", params={"scope": SCOPE})).json() == [updated.json()]


async def test_stop_rule_scope_must_match_the_variant_project(api):
    api.browser()
    variant = await api.lab.variant()
    client = api.client
    params = {"scope": SCOPE, "variant_id": str(variant.id)}
    created = await client.post(
        "stop-rules",
        json={
            "scope": SCOPE,
            "rule": RULE,
            "applies_to": {"ideas": ["cnn"], "variants": ["cnn/v1"]},
        },
    )
    assert created.status_code == 201
    assert len((await client.get("stop-rules", params=params)).json()) == 1
    foreign = {**params, "scope": SCOPE + "-other"}
    assert (await client.get("stop-rules", params=foreign)).status_code == 404
    api.browser(OTHER)
    assert (await client.get("stop-rules", params=params)).status_code == 404


@pytest.mark.parametrize(
    "selection",
    [
        {"ideas": "cnn"},
        {"ideas": []},
        {"ideas": ["cnn/wrong"]},
        {"variants": ["cnn"]},
        {"variants": [False]},
        {"derived_only": "false"},
        {"derived_only": 0},
        {"ideas": None},
    ],
)
async def test_invalid_selection_is_never_silently_widened(api, selection):
    api.browser()
    result = await api.client.post(
        "stop-rules", json={"scope": SCOPE, "rule": RULE, "applies_to": selection}
    )
    assert result.status_code == 422
    assert (await api.client.get("stop-rules/all", params={"scope": SCOPE})).json() == []


@pytest.mark.parametrize(
    "bad",
    [
        {"op": "below_value", "at_step": True, "value": 3},
        {"op": "below_value", "at_step": -1, "value": 3},
        {"op": "below_value", "at_step": 1, "value": False},
        {"op": "below_value", "at_step": 1, "value": float("nan")},
        {"op": "below_value", "at_step": 1, "value": float("inf")},
        {"op": "below_baseline", "baseline": "B-01", "at_step": 1, "same_step": 1},
        {"op": "no_improve", "patience": 1, "and_below_parent_same_step": "false"},
        {"op": "nonfinite", "metric": "  "},
    ],
)
def test_stop_conditions_reject_invalid_numbers_and_flags(bad):
    with pytest.raises(InvalidRule):
        check_rule(StopRule(UUID(int=2), SCOPE, "R1", {**RULE, **bad}))
