"""Regression for compound payment routes without contacting a public site."""

import pytest

from app.crawler.public_assessment_scope import (
    BROWSER_VERSION,
    LEGACY_BROWSER_VERSION,
    browser_contract,
    exclusion,
    validate_browser_contract,
)

ROOT = "https://fixture.example.org/"


@pytest.mark.parametrize(
    "path",
    [
        "pay-a-bill/",
        "billing/",
        "pay-bill/",
        "payment-portal/",
        "invoice-payment/",
        "online-payment/",
        "accounting/PAY_A_BILL.HTML",
        "public/%70ay-a-bill/",
        "public/pay%20a%20bill/",
        "public/pay-a-bill;session=x/",
        "payABill/",
        "make-a-payment/",
        "billing-portal/",
        "order-pay/",
        "order-received/",
    ],
)
def test_new_policy_excludes_billing_aliases_but_legacy_retains_meaning(path):
    assert exclusion(ROOT + path, policy=BROWSER_VERSION) == "assessment_commerce_path"
    assert exclusion(ROOT + path, policy=LEGACY_BROWSER_VERSION) is None


@pytest.mark.parametrize(
    "query",
    [
        "pay-for-order=true",
        "invoice_id=fixture",
        "payment.intent=fixture",
        "payment_token%5B%5D=fixture",
        "client_secret=fixture",
    ],
)
def test_payment_action_queries(query):
    assert exclusion(ROOT + "public?" + query, policy=BROWSER_VERSION) == "assessment_action_query"
    assert exclusion(ROOT + "public?" + query, policy=LEGACY_BROWSER_VERSION) is None


@pytest.mark.parametrize(
    "path",
    [
        "hvac-financing/",
        "payment-options/",
        "payment-policy/",
        "assets/cart.js",
        "assets/billing.js",
        "assets/pay-a-bill.css",
        "furnace-service-repair/",
        "get-a-free-quote/",
        "schedule-a-service/",
        "search?q=pay-a-bill",
    ],
)
def test_positive_public_controls(path):
    assert exclusion(ROOT + path, policy=BROWSER_VERSION) is None


def test_redirects_and_ambiguous_encoding():
    for path in ("/pay-a-bill/", "pay-a-bill/", "//fixture.example.org/billing/"):
        assert exclusion(path, ROOT, policy=BROWSER_VERSION) == "assessment_commerce_path"
    for version in (LEGACY_BROWSER_VERSION, BROWSER_VERSION):
        assert exclusion("../page", ROOT, policy=version) == "assessment_ambiguous_url"
        assert exclusion(ROOT + "pay%252Da-bill/", policy=version) == "assessment_ambiguous_url"
        assert exclusion(ROOT + "wp-login.php", policy=version) == "assessment_account_path"


def test_contracts_are_version_specific_and_historical_readable():
    old = browser_contract(LEGACY_BROWSER_VERSION)
    new = browser_contract()
    assert old == dict(new, version=LEGACY_BROWSER_VERSION)
    assert old != new
    for policy, contract in ((LEGACY_BROWSER_VERSION, old), (BROWSER_VERSION, new)):
        validate_browser_contract(
            dict(public_assessment_policy=policy, public_assessment_contract=contract)
        )
    with pytest.raises(ValueError, match="differs"):
        validate_browser_contract(
            dict(public_assessment_policy=BROWSER_VERSION, public_assessment_contract=old)
        )
    with pytest.raises(ValueError, match="differs"):
        validate_browser_contract(
            dict(public_assessment_policy=LEGACY_BROWSER_VERSION, public_assessment_contract=new)
        )
