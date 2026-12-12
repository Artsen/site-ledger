"""Regression for PHP/WordPress request aliases; retain the frozen v1 contract."""

import unittest

from app.crawler.public_assessment_scope import LEGACY_VERSION, VERSION, exclusion

ROOT = "https://fixture.example.org/"


class Tests(unittest.TestCase):
    def test_wordpress_account_and_action_aliases(self):
        for path in ("wp-login.php", "wp-signup.php", "wp-activate.php", "shop/%77p-login.php"):
            with self.subTest(path=path):
                self.assertEqual(exclusion(ROOT + path), "assessment_account_path")
        for path in ("admin-ajax.php", "admin-post.php"):
            self.assertEqual(exclusion(ROOT + path), "assessment_action_path")

    def test_php_base_action_keys(self):
        for query in (
            "rest_route=/wc/store/v1/cart",
            "add-to-cart[]=42",
            "action%5B%5D=delete",
            "wc_ajax[0]=cart",
            "add.to.cart=42",
            "add+to+cart=42",
            "wc-store-api=1",
            "rest%2Eroute=/example",
            "q=ok&add_to_cart%5Bsku%5D=42",
        ):
            with self.subTest(query=query):
                self.assertEqual(exclusion(ROOT + "product?" + query), "assessment_action_query")

    def test_public_assets_and_search_values_remain_eligible(self):
        for path in (
            "assets/wp-login.js",
            "assets/cart.js",
            "search?q=add-to-cart[]",
            "product?sku[]=42",
            "product?filter.color=red",
            "guides/using-wp-login",
        ):
            self.assertIsNone(exclusion(ROOT + path), path)

    def test_original_policy_is_unchanged(self):
        for path in (
            "wp-login.php",
            "product?add-to-cart[]=42",
            "product?add.to.cart=42",
            "product?rest_route=/wc/store/v1/cart",
        ):
            self.assertIsNone(exclusion(ROOT + path, policy=LEGACY_VERSION))
            self.assertIsNotNone(exclusion(ROOT + path, policy=VERSION))
        self.assertEqual(
            exclusion(ROOT + "my-account", policy=LEGACY_VERSION), "assessment_account_path"
        )
        with self.assertRaises(ValueError):
            exclusion(ROOT, policy="unsupported")


if __name__ == "__main__":
    unittest.main()
