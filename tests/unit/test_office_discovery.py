from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from mantle.files.office_discovery import InvalidDiscovery, action_url, origin

OFFICE = "https://office.example.test"
PUBLIC = "https://mantle.example.test"
KEY = UUID(int=100)
URL = OFFICE + "/browser/test-123/cool.html?"


def fixture(url=URL):
    return (
        '<wopi-discovery><net-zone name="external-https"><app name="writer">'
        f'<action name="edit" ext="docx" urlsrc="{url}" />'
        f'<action name="view" ext="docx" urlsrc="{URL}readonly=1" />'
        "</app></net-zone></wopi-discovery>"
    ).encode()


def edit(data):
    return action_url(data, OFFICE, PUBLIC, KEY, "docx", "edit")


def test_action_for_the_exact_extension_and_mode():
    selected = edit(fixture(URL + "&lt;ui=UI_LLCC&amp;&gt;"))
    assert parse_qs(urlsplit(selected).query) == {"WOPISrc": [PUBLIC + "/wopi/files/" + str(KEY)]}
    view = action_url(fixture(), OFFICE, PUBLIC, KEY, "DOCX", "view")
    assert parse_qs(urlsplit(view).query)["readonly"] == ["1"]
    with pytest.raises(InvalidDiscovery):
        action_url(fixture(), OFFICE, PUBLIC, KEY, "xlsx", "edit")


@pytest.mark.parametrize(
    "url",
    [
        "https://other.example.test/browser/test/cool.html",
        "https://office.example.test.other.example.test/browser/test/cool.html",
        URL + "wopisrc=other",
        URL + "access_token=sample",
        URL + "#fragment",
        OFFICE + "/browser/../cool.html",
        OFFICE + "/assets/unrelated",
    ],
)
def test_untrusted_actions(url):
    with pytest.raises(InvalidDiscovery):
        edit(fixture(url))


@pytest.mark.parametrize(
    "value",
    [
        "http://office.example.test",
        "https://office.example.test/path",
        "https://user@office.example.test",
        OFFICE + "?a=1",
    ],
)
def test_reject_origin_with_extra_components(value):
    with pytest.raises(InvalidDiscovery):
        origin(value)


def test_ports_do_not_isolate_session_cookies():
    with pytest.raises(InvalidDiscovery):
        action_url(fixture(), OFFICE, OFFICE + ":8443", KEY, "docx", "edit")


def test_bounded_input_and_no_entities():
    extra = f'<action name="edit" ext="docx" urlsrc="{URL}a=1"/>'.encode()
    for raw in (
        b"",
        b"<test>",
        b" " * (512 * 1024 + 1),
        b"<!DOCTYPE wopi-discovery>" + fixture(),
        fixture().replace(b"</app>", extra + b"</app>"),
    ):
        with pytest.raises(InvalidDiscovery):
            edit(raw)
