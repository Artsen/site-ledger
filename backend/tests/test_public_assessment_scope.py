import unittest

from app.crawler.public_assessment_scope import exclusion

ROOT = "https://fixture.example.org/"


class Tests(unittest.TestCase):
    def test_account_aliases_and_nested_encoded_segments(self):
        for path in (
            "my-account/",
            "shop/MY_ACCOUNT.php",
            "%6dy-account",
            "store%2faccount",
            "login;session=ignored",
        ):
            with self.subTest(path=path):
                self.assertEqual(exclusion(ROOT + path), "assessment_account_path")

    def test_transaction_and_action_paths(self):
        for path in ("cart", "store/checkout/", "bag", "payment.html", "product/add-to-cart"):
            self.assertEqual(exclusion(ROOT + path), "assessment_commerce_path")
        for path in ("wp-admin", "nested/wp-json", "delete", "remove", "unsubscribe"):
            self.assertEqual(exclusion(ROOT + path), "assessment_action_path")

    def test_action_keys_before_normalization(self):
        for query in (
            "add-to-cart=123",
            "ADD_TO_CART=123",
            "%61ction=anything",
            "wc%2Dajax=checkout",
            "a=1;remove_item=3",
            "x=2&logout",
        ):
            self.assertEqual(exclusion(ROOT + "product?" + query), "assessment_action_query")
        self.assertEqual(exclusion("?add-to-cart=4", ROOT + "product"), "assessment_action_query")

    def test_safe_assets_and_public_documents(self):
        for path in (
            "",
            "product/wedding-cake",
            "product-category/parts",
            "shopping-cart-guide",
            "faq",
            "assets/cart.js?ver=2",
            "style.css?color=red",
            "search?q=account",
            "product?sku=42&ref=cart",
        ):
            self.assertIsNone(exclusion(ROOT + path), path)

    def test_ambiguous_inputs_fail_closed(self):
        for path in (
            "%2561ccount",
            "%2e%2e/cart",
            "abc%ZZ",
            "x%00",
            "a%5caccount",
            "item?%2561ction=1",
            "item?a%26action=1",
            "x?%ff=1",
        ):
            self.assertEqual(exclusion(ROOT + path), "assessment_ambiguous_url", path)
        for url in (
            "javascript:alert(1)",
            "https://u@fixture.example.org/",
            "https://fixture.example.org:bad/",
            "https://fixture.example.org/a\\cart",
        ):
            self.assertEqual(exclusion(url), "assessment_ambiguous_url")

    def test_relative_and_cross_origin(self):
        self.assertEqual(exclusion("../my-account/", ROOT + "shop/item"), "assessment_account_path")
        self.assertEqual(
            exclusion("//other.example.org/checkout", ROOT), "assessment_commerce_path"
        )
        self.assertIsNone(exclusion("//cdn.example.org/assets/cart.js", ROOT))


if __name__ == "__main__":
    unittest.main()
