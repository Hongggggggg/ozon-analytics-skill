import importlib.util
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).with_name("ozon_analytics.py")
SPEC = importlib.util.spec_from_file_location("ozon_analytics", MODULE_PATH)
ozon = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(ozon)


class FakeClient:
    def __init__(self, responses=None, failure_metrics=None):
        self.responses = list(responses or [])
        self.failure_metrics = set(failure_metrics or [])
        self.calls = []

    def post(self, path, payload):
        self.calls.append((path, payload))
        if path == ozon.ANALYTICS_PATH:
            metrics = payload["metrics"]
            if any(metric in self.failure_metrics for metric in metrics):
                raise ozon.OzonError(403, "metric unavailable")
            values = {
                "hits_view_search": 20,
                "hits_view_pdp": 5,
                "hits_view": 30,
                "session_view_search": 10,
                "session_view_pdp": 2,
                "session_view": 12,
                "hits_tocart": 1,
                "ordered_units": 2,
                "revenue": 100,
                "position_search": 50,
            }
            row_values = [values.get(metric, 0) for metric in metrics]
            return {
                "result": {
                    "data": [{"dimensions": [{"id": "123", "name": "Product"}], "metrics": row_values}],
                    "totals": row_values,
                },
                "timestamp": "2026-08-17 00:00:00",
            }
        if path == ozon.PRODUCT_INFO_PATH:
            return {
                "items": [{
                    "id": 7,
                    "sku": 123,
                    "offer_id": "OFFER-1",
                    "name": "Test product",
                    "model_info": {"model_id": 99},
                    "statuses": {"status_name": "Selling"},
                }]
            }
        if path == ozon.VALIDATE_PATH:
            return {"result": {"items": []}}
        raise AssertionError(path)


class AnalyticsTests(unittest.TestCase):
    def test_metric_groups_expand_without_duplicates(self):
        metrics = ozon.expand_metrics(["traffic", "sales", "traffic"])
        self.assertEqual(len(metrics), len(set(metrics)))
        self.assertIn("hits_view_search", metrics)
        self.assertIn("revenue", metrics)

    def test_fetch_keeps_available_metrics_when_one_is_forbidden(self):
        client = FakeClient(failure_metrics={"position_search"})
        rows, totals, unavailable, warnings, _ = ozon.fetch_analytics(
            client,
            date(2026, 8, 1),
            date(2026, 8, 1),
            ["hits_view", "ordered_units", "position_search"],
        )
        self.assertEqual(rows[0]["hits_view"], 30)
        self.assertEqual(totals["ordered_units"], 2)
        self.assertEqual(unavailable, ["position_search"])
        self.assertTrue(warnings)

    def test_merged_product_recomputes_rate_and_weighted_position(self):
        rows = [
            {"sku": "1", "model_id": 8, "title": "A", "hits_view_search": 10, "hits_view_pdp": 2,
             "hits_tocart": 1, "session_view": 5, "position_search": 100},
            {"sku": "2", "model_id": 8, "title": "A", "hits_view_search": 30, "hits_view_pdp": 3,
             "hits_tocart": 1, "session_view": 15, "position_search": 20},
        ]
        result = ozon.aggregate_products(
            rows,
            ["hits_view_search", "hits_view_pdp", "hits_tocart", "session_view", "position_search"],
        )[0]
        self.assertEqual(result["variant_count"], 2)
        self.assertEqual(result["hits_view_search"], 40)
        self.assertAlmostEqual(result["detail_view_rate"], 12.5)
        self.assertAlmostEqual(result["conv_tocart"], 10)
        self.assertAlmostEqual(result["position_search"], 40)

    def test_build_report_maps_sku_and_model(self):
        report = ozon.build_report(
            FakeClient(),
            date(2026, 8, 1),
            date(2026, 8, 1),
            ["hits_view_search", "hits_view_pdp", "hits_view", "ordered_units", "revenue"],
            "both",
            "none",
        )
        self.assertEqual(report["sku_rows"][0]["offer_id"], "OFFER-1")
        self.assertEqual(report["product_rows"][0]["model_id"], 99)
        self.assertEqual(report["overview"]["detail_view_rate"], 25)

    def test_credentials_are_saved_only_after_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = mock.Mock(project_root=root, client_id="555")
            with mock.patch.dict("os.environ", {"OZON_API_KEY": "secret-key"}), mock.patch.object(
                ozon, "OzonClient", return_value=FakeClient()
            ):
                result = ozon.command_credentials(args)
            saved = json.loads((root / ".ozon" / "credentials.json").read_text(encoding="utf-8"))
            self.assertEqual(saved, {"client_id": "555", "api_key": "secret-key"})
            self.assertNotIn("secret-key", json.dumps(result))
            self.assertIn(".ozon/credentials.json", (root / ".gitignore").read_text(encoding="utf-8"))

    def test_markdown_labels_ratio_as_not_ctr(self):
        report = ozon.build_report(
            FakeClient(), date(2026, 8, 1), date(2026, 8, 1), ["hits_view_search", "hits_view_pdp"], "both", "none"
        )
        text = ozon.markdown_report(report)
        self.assertIn("非CTR", text)

    def test_excel_report_contains_expected_sheets(self):
        report = ozon.build_report(
            FakeClient(), date(2026, 8, 1), date(2026, 8, 1), ["hits_view", "ordered_units", "revenue"], "both", "none"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.xlsx"
            ozon.write_excel(path, report)
            from openpyxl import load_workbook
            workbook = load_workbook(path, read_only=True)
            self.assertEqual(
                workbook.sheetnames,
                ["店铺总览", "合并商品", "SKU明细", "指标说明", "查询信息"],
            )
            workbook.close()


if __name__ == "__main__":
    unittest.main()
