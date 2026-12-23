from odoo.tests import TransactionCase, tagged


def log(**attributes):
    return {
        "id": "AQ1",
        "attributes": {"timestamp": "2026-12-23T18:00:00Z", "attributes": attributes},
    }


@tagged("post_install", "-at_install")
class TestUpdaterAuditRow(TransactionCase):
    def row(self, **attributes):
        return self.env["lqa.updater.service"]._audit_row(log(**attributes))

    def test_classic_prices_differ_brings_prices_and_other_classics(self):
        row = self.row(
            sku="SKU1",
            outcome="skipped",
            reason="classic-prices-differ",
            classic={
                "itemId": "MLA1",
                "price": 90000,
                "listPrice": 100000,
                "listPrices": [100000, 95000.5],
                "others": ["MLA2", "MLA3"],
            },
        )
        self.assertEqual(row["reason"], "classic-prices-differ")
        self.assertEqual(row["classic_list_price"], 100000)
        self.assertEqual(row["classic_list_prices"], [100000, 95000.5])
        self.assertEqual(row["classic_others"], ["MLA2", "MLA3"])

    def test_premium_not_syncable_brings_statuses(self):
        row = self.row(
            outcome="skipped",
            reason="premium-not-syncable",
            premium={"statusesFound": ["payment_required", "closed"]},
        )
        self.assertEqual(row["premium_statuses"], ["payment_required", "closed"])

    def test_odd_values_are_dropped(self):
        row = self.row(
            outcome="skipped",
            reason="classic-prices-differ",
            classic={
                "listPrices": [100, "100", True, None],
                "others": ["MLA9", "javascript:alert(1)", 7],
            },
            premium={"statusesFound": "closed"},
        )
        self.assertEqual(row["classic_list_prices"], [100])
        self.assertEqual(row["classic_others"], ["MLA9"])
        self.assertEqual(row["premium_statuses"], [])

    def test_old_logs_still_work(self):
        row = self.row(
            outcome="skipped",
            reason="ambiguous-sku",
            classicItemId="MLA1",
            classicPrice=1000,
        )
        self.assertEqual(row["classic_id"], "MLA1")
        self.assertIsNone(row["classic_list_price"])
        self.assertEqual(row["classic_others"], [])
