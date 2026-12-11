import pytest

from app.browser.task_probe_scope import exact_scope, verify_frozen


def test_exact_scope_is_narrow_and_verifiable():
    url = "https://example.org/products/bicycle"
    config = exact_scope(url)
    assert config == dict(
        allowed_host_patterns=["example.org"],
        follow_subdomains=False,
        included_path_prefixes=["/products/bicycle"],
        max_redirects=0,
        allow_private_networks=False,
    )
    verify_frozen(url, config)
    for key, value in [
        ("allow_private_networks", True),
        ("follow_subdomains", True),
        ("max_redirects", 1),
        ("included_path_prefixes", ["/"]),
        ("allowed_host_patterns", ["*"]),
    ]:
        with pytest.raises(ValueError):
            verify_frozen(url, dict(config, **{key: value}))


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org/",
        "https://example.org/cart",
        "https://example.org/shop/checkout.php",
        "https://example.org/a%2fcheckout",
        "https://example.org/%252fcheckout",
        "https://example.org/a/../b",
        "https://example.org/?action=delete",
        "https://user@example.org/",
        "https://example.org/#fragment",
        "https://example.org:8443/",
        "https://example.org/Unsubscribe",
        "https://example.org/a%0a",
    ],
)
def test_unsafe_or_ambiguous_document_rejected(url):
    with pytest.raises(ValueError):
        exact_scope(url)
