"""Native option selection: real Chromium, synthetic documents only."""

import pytest
from test_task_probe import run, verify_images

from app.browser.task_probe import MODES

MODE = MODES[2]
SELECT = (
    '<label>Frame size<select name="variant-size">'
    '<option value="private-a">Medium</option><option value="private-b">Large</option>'
    "</select></label>"
)


@pytest.mark.parametrize("viewport", [(1440, 900), (390, 844)])
def test_native_variant_and_recovery(viewport):
    html = (
        '<form><input type="hidden" name="token" value="private-token">'
        + SELECT
        + "<button>Buy now</button></form>"
    )
    result, _, requests = run(html, MODE, viewport=viewport)
    assert result.manifest["state"] == "observed"
    assert result.manifest["outcome"] == "variant_selected_and_restored"
    assert result.manifest["steps"][1]["selection_changed"] is True
    assert result.manifest["steps"][2]["selection_restored"] is True
    assert result.manifest["steps"][0]["tag"] == "select"
    assert not requests
    assert b"private-" not in result.encoded()
    verify_images(result, viewport)
    assert result.images[0].content != result.images[1].content


@pytest.mark.parametrize(
    "html",
    [
        '<select name="shipping-country"><option>Canada</option><option>US</option></select>',
        '<select name="size" multiple><option selected>A</option><option>B</option></select>',
        '<select name="size"><option selected value="">Choose</option><option>B</option></select>',
        '<select name="size"><option>A</option><option disabled>B</option></select>',
        '<form><input type="email">' + SELECT + "</form>",
        "<fieldset disabled>" + SELECT + "</fieldset>",
    ],
)
def test_ineligible_variant_never_acted_on(html):
    result, _, requests = run(html, MODE)
    assert result.manifest["state"] == "not_applicable"
    assert result.manifest["stop_reason"] == "no_eligible_variant_select"
    assert not result.manifest["steps"] and not requests


def test_replaced_select_is_not_used_for_recovery():
    result, _, _ = run(
        SELECT + '<script>document.querySelector("select").onchange='
        "e=>e.target.replaceWith(e.target.cloneNode(true));</script>",
        MODE,
    )
    assert result.manifest["state"] == "partial"
    assert result.manifest["outcome"] is None
    assert result.manifest["stop_reason"] == "target_changed"
    assert len(result.manifest["steps"]) == 1


def test_value_change_is_not_a_confirmed_recovery():
    result, _, _ = run(
        SELECT + '<script>document.querySelector("select").onchange='
        'e=>e.target.options[0].value="changed";</script>',
        MODE,
    )
    assert result.manifest["state"] == "partial"
    assert result.manifest["outcome"] is None
    assert result.manifest["stop_reason"] == "target_changed"


def test_reset_handler_records_no_selection_change():
    result, _, _ = run(
        SELECT + '<script>document.querySelector("select").onchange='
        "e=>{e.target.selectedIndex=0};</script>",
        MODE,
    )
    assert result.manifest["state"] == "partial"
    assert result.manifest["outcome"] == "variant_selection_not_observed"
    assert result.manifest["steps"][1]["selection_changed"] is False
    assert len(result.images) == 2


def test_freeze_failure_never_selects():
    result, _, _ = run(SELECT, MODE, break_freeze=True)
    assert result.manifest["state"] == "unavailable"
    assert not result.images and not result.manifest["steps"]
