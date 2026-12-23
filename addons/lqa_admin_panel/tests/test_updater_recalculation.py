import json
from unittest.mock import patch

import requests

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

RUN = {
    "runId": "r1",
    "state": "running",
    "startedAt": "2026-12-23T12:00:00.000Z",
    "finishedAt": None,
    "dryRun": True,
    "pricing": {"totalPercentage": 18},
    "classics": 1000,
    "outcomes": {"dry-run": 400, "skipped": 600},
    "lastError": None,
}


class FakeApis:
    """Catalog Sync y el Actualizador de mentira, con sus llamadas anotadas."""

    def __init__(self):
        self.variables = {"iva": 10.0}
        self.running = False
        self.run = None
        self.calls = []
        self.fail = {}

    def __call__(self, method, url, headers=None, data=None, **_kwargs):
        path = "/" + url.split("/", 3)[3]
        self.calls.append((method, path, headers.get("x-source-process")))
        status, body = self._answer(method, path, data)
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(body).encode()
        return response

    def _answer(self, method, path, data):
        if (method, path) in self.fail:
            return self.fail[method, path], {"message": "fallo"}
        if path == "/status":
            return 200, {"config": {"dryRun": True}}
        if path == "/update-catalog/variables":
            rows = [{"name": k, "value": v} for k, v in self.variables.items()]
            return 200, {"variables": rows}
        if path.startswith("/update-catalog/variables/"):
            name = path.rsplit("/", 1)[1]
            if method == "DELETE":
                del self.variables[name]
            else:
                self.variables[name] = json.loads(data)["value"]
            return 200, {"cacheInvalidated": True}
        if method == "GET":
            return 200, {"running": self.running, "run": self.run}
        if method == "DELETE":
            cancelled, self.running = self.running, False
            return 200, {"cancelled": cancelled, "run": self.run}
        if self.running:
            return 409, {"message": "already running", "run": self.run}
        self.running, self.run = True, dict(RUN)
        return 202, self.run

    def launches(self):
        return [
            (method, source)
            for method, path, source in self.calls
            if path == "/premium-pricing/recalculate" and method != "GET"
        ]


@tagged("post_install", "-at_install")
class TestUpdaterRecalculation(TransactionCase):
    def setUp(self):
        super().setUp()
        params = self.env["ir.config_parameter"].sudo()
        params.set_param("lqa_admin_panel.updater_api_url", "http://updater.test")
        params.set_param("lqa_admin_panel.updater_api_key", "test")
        params.set_param("lqa_admin_panel.mercadolibre_catalog_api_key", "test")
        self.apis = FakeApis()
        patcher = patch(
            "odoo.addons.lqa_admin_panel.models.api_client.requests.request", self.apis
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = self._as("lqa_admin_panel.group_lqa_admin")

    def _as(self, group):
        user = new_test_user(self.env, "u-" + group.rsplit("_", 1)[1], "base.group_user," + group)
        return self.env["lqa.updater.service"].with_user(user)

    def test_button_starts_reports_and_cancels(self):
        self.assertTrue(self.service.start_recalculation())
        data = self.service.get_recalculation()
        self.assertTrue(data["running"])
        self.assertTrue(data["simulation"])
        self.assertEqual(data["run"]["reviewed"], 1000)
        self.assertEqual(data["run"]["changed"], 400)
        with self.assertRaisesRegex(UserError, "Ya hay un recálculo"):
            self.service.start_recalculation()
        self.assertTrue(self.service.cancel_recalculation())

    def test_saving_variables_recalculates(self):
        result = self.service.save_variables({"iva": 12}, {"iva": 10})
        self.assertEqual(result["recalculation"], {"started": True, "error": False})
        self.assertEqual(self.apis.launches(), [("POST", "panel-variables")])
        # Primero se guarda: el recalculo lee las variables al arrancar.
        methods = [(m, p) for m, p, _s in self.apis.calls]
        self.assertLess(
            methods.index(("PUT", "/update-catalog/variables/iva")),
            methods.index(("POST", "/premium-pricing/recalculate")),
        )

    def test_saving_replaces_the_running_one(self):
        self.apis.running, self.apis.run = True, dict(RUN)
        result = self.service.save_variables({"iva": 12}, {"iva": 10})
        self.assertTrue(result["recalculation"]["started"])
        self.assertEqual([m for m, _s in self.apis.launches()], ["POST", "DELETE", "POST"])

    def test_saved_variables_survive_a_failed_launch(self):
        self.apis.fail["POST", "/premium-pricing/recalculate"] = 503
        result = self.service.save_variables({"iva": 12}, {"iva": 10})
        self.assertEqual(result["applied"], 1)
        self.assertFalse(result["recalculation"]["started"])
        self.assertIn("no pudo leer las variables", result["recalculation"]["error"])
        self.assertEqual(self.apis.variables, {"iva": 12})
        self.assertEqual(self.service.get_variables()["history"][0]["value_after"], 12)

    def test_no_launch_when_nothing_or_only_part_was_saved(self):
        self.service.save_variables({"iva": 10}, {"iva": 10})
        self.apis.fail["PUT", "/update-catalog/variables/envio"] = 500
        result = self.service.save_variables({"iva": 12, "envio": 5}, {"iva": 10})
        self.assertEqual(result["applied"], 1)
        self.assertTrue(result["error"])
        self.assertEqual(self.apis.launches(), [])

    def test_without_key_saves_but_does_not_launch(self):
        self.env["ir.config_parameter"].sudo().set_param("lqa_admin_panel.updater_api_key", "")
        self.assertFalse(self.service.get_recalculation()["configured"])
        result = self.service.save_variables({"iva": 12}, {"iva": 10})
        self.assertEqual(result["applied"], 1)
        self.assertFalse(result["recalculation"]["started"])
        self.assertEqual(self.apis.launches(), [])

    def test_abandoned_run_is_not_shown_as_running(self):
        self.apis.run = dict(RUN)
        data = self.service.get_recalculation()
        self.assertFalse(data["running"])
        self.assertEqual(data["run"]["state"], "expired")

    def test_only_admins_start_or_cancel(self):
        user = self._as("lqa_admin_panel.group_lqa_commercial_user")
        self.assertFalse(user.get_recalculation()["can_run"])
        with self.assertRaises(AccessError):
            user.start_recalculation()
        with self.assertRaises(AccessError):
            user.cancel_recalculation()
        self.assertEqual(self.apis.launches(), [])


@tagged("post_install", "-at_install")
class TestUpdaterRunsScreen(TransactionCase):
    def test_manual_runs_screen_is_in_the_updater_menu(self):
        menu = self.env.ref("lqa_admin_panel.menu_lqa_updater_runs")
        self.assertEqual(menu.parent_id, self.env.ref("lqa_admin_panel.menu_lqa_updater"))
        self.assertEqual(menu.action.tag, "lqa_admin_panel.updater_runs")
        section = self.env.ref("lqa_admin_panel.panel_section_updater_runs")
        self.assertEqual(section.module_id, self.env.ref("lqa_admin_panel.panel_module_updater"))
        self.assertEqual(section.action_xmlid, "lqa_admin_panel.action_lqa_updater_runs")


@tagged("post_install", "-at_install")
class TestRecalculationLog(TransactionCase):
    def setUp(self):
        super().setUp()
        self.service = self.env["lqa.updater.service"]

    def test_page_line_becomes_one_row_per_changed_premium(self):
        log = {
            "attributes": {
                "timestamp": "2026-12-23T12:00:00.000Z",
                "message": "Premium recalculate page processed",
                "attributes": {
                    "runId": "r1",
                    "page": 4,
                    "changes": [
                        {
                            "sku": "ABC-1",
                            "classic": "MLA111",
                            "premium": "MLA222",
                            "classicPrice": 100000,
                            "changes": {"price": [115000, 118000], "stock": [3, 5]},
                        },
                        "basura",
                    ],
                },
            }
        }
        rows = self.service._recalculation_changes(log)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["premium"], "MLA222")
        self.assertEqual(rows[0]["page"], 4)
        self.assertEqual(
            rows[0]["fields"],
            [
                {"name": "price", "before": 115000, "after": 118000},
                {"name": "stock", "before": 3, "after": 5},
            ],
        )

    def test_retried_page_is_a_warning_not_a_failure(self):
        event = self.service._recalculation_event(
            {
                "id": "e1",
                "attributes": {
                    "message": "Premium recalculate page attempt failed",
                    "attributes": {"page": 3, "attemptsMade": 1, "maxAttempts": 3, "error": "503"},
                },
            }
        )
        self.assertEqual(event["tone"], "warn")
        self.assertEqual(event["attempts"], "1/3")

    def test_log_without_datadog_keys_says_so(self):
        params = self.env["ir.config_parameter"].sudo()
        params.set_param("lqa_admin_panel.datadog_api_key", "")
        params.set_param("lqa_admin_panel.datadog_app_key", "")
        result = self.service.get_recalculation_log("r1")
        self.assertFalse(result["configured"])

    def test_log_rejects_odd_run_ids(self):
        params = self.env["ir.config_parameter"].sudo()
        params.set_param("lqa_admin_panel.datadog_api_key", "x")
        params.set_param("lqa_admin_panel.datadog_app_key", "y")
        with self.assertRaises(UserError):
            self.service.get_recalculation_log('r1" OR service:*')
