#!/usr/bin/env python3
"""Read-only Ozon Seller analytics collector and report generator."""

from __future__ import annotations

import argparse
import csv
import getpass
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


API_BASE = "https://api-seller.ozon.ru"
ANALYTICS_PATH = "/v1/analytics/data"
PRODUCT_INFO_PATH = "/v3/product/info/list"
VALIDATE_PATH = "/v3/product/list"

METRIC_GROUPS = {
    "traffic": [
        "hits_view_search", "hits_view_pdp", "hits_view",
        "session_view_search", "session_view_pdp", "session_view",
    ],
    "cart": [
        "hits_tocart_search", "hits_tocart_pdp", "hits_tocart",
        "conv_tocart_search", "conv_tocart_pdp", "conv_tocart",
    ],
    "sales": ["ordered_units", "revenue", "delivered_units"],
    "after-sales": ["returns", "cancellations"],
    "ranking": ["position_search"],
}
ALL_METRICS = list(dict.fromkeys(metric for values in METRIC_GROUPS.values() for metric in values))
RATE_METRICS = {"conv_tocart_search", "conv_tocart_pdp", "conv_tocart"}
COUNT_METRICS = {
    "hits_view_search", "hits_view_pdp", "hits_view", "session_view_search",
    "session_view_pdp", "session_view", "hits_tocart_search",
    "hits_tocart_pdp", "hits_tocart", "ordered_units", "delivered_units",
    "returns", "cancellations",
}
METRIC_LABELS = {
    "hits_view_search": "搜索/类目展示",
    "hits_view_pdp": "商品详情浏览",
    "hits_view": "全渠道浏览",
    "session_view_search": "搜索浏览会话",
    "session_view_pdp": "详情页会话",
    "session_view": "浏览会话",
    "hits_tocart_search": "搜索渠道加购",
    "hits_tocart_pdp": "详情页加购",
    "hits_tocart": "总加购",
    "conv_tocart_search": "搜索加购转化率",
    "conv_tocart_pdp": "详情页加购转化率",
    "conv_tocart": "总加购转化率",
    "ordered_units": "下单件数",
    "revenue": "下单金额",
    "delivered_units": "送达件数",
    "returns": "退货件数",
    "cancellations": "取消件数",
    "position_search": "平均搜索位置",
}


class OzonError(RuntimeError):
    def __init__(self, status: int | None, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def project_paths(project_root: Path) -> dict[str, Path]:
    return {
        "credentials": project_root / ".ozon" / "credentials.json",
        "runtime": project_root / ".ozon" / "runtime",
        "reports": project_root / "reports",
        "gitignore": project_root / ".gitignore",
    }


def safe_error_text(raw: str) -> str:
    try:
        data = json.loads(raw)
        text = json.dumps(data, ensure_ascii=False)
    except Exception:
        text = raw
    return text[:1500].replace("\r", " ").replace("\n", " ")


class OzonClient:
    def __init__(self, client_id: str, api_key: str, *, retries: int = 3):
        self.client_id = client_id.strip()
        self.api_key = api_key.strip()
        self.retries = retries

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        for attempt in range(self.retries + 1):
            request = urllib.request.Request(
                API_BASE + path,
                data=body,
                headers={
                    "Client-Id": self.client_id,
                    "Api-Key": self.api_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                raw = error.read().decode("utf-8", "replace")
                retry_after = float(error.headers.get("Retry-After", "0") or 0)
                if error.code == 429 or 500 <= error.code < 600:
                    if attempt < self.retries:
                        time.sleep(retry_after or min(2**attempt, 8))
                        continue
                raise OzonError(error.code, safe_error_text(raw), retry_after or None) from None
            except (urllib.error.URLError, TimeoutError) as error:
                if attempt < self.retries:
                    time.sleep(min(2**attempt, 8))
                    continue
                raise OzonError(None, str(error)) from None
        raise OzonError(None, "Ozon request failed")


def ensure_gitignore(project_root: Path) -> None:
    path = project_paths(project_root)["gitignore"]
    required = [".ozon/credentials.json", ".ozon/runtime/", "__pycache__/", "*.pyc"]
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = existing.splitlines()
    changed = False
    for entry in required:
        if entry not in lines:
            lines.append(entry)
            changed = True
    if changed or not path.exists():
        path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def atomic_json_write(path: Path, data: Any, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        if private:
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_credentials(project_root: Path) -> tuple[str, str]:
    path = project_paths(project_root)["credentials"]
    if not path.exists():
        raise OzonError(None, "Missing .ozon/credentials.json; run credentials first")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        client_id = str(data["client_id"]).strip()
        api_key = str(data["api_key"]).strip()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise OzonError(None, f"Invalid credentials file: {error}") from None
    if not client_id or not api_key:
        raise OzonError(None, "Credentials file contains empty values")
    return client_id, api_key


def validate_credentials(client: OzonClient) -> None:
    client.post(VALIDATE_PATH, {"filter": {"visibility": "ALL"}, "last_id": "", "limit": 1})


def expand_metrics(requested: Iterable[str]) -> list[str]:
    values = list(requested) or ["all"]
    expanded: list[str] = []
    for value in values:
        normalized = value.strip().lower().replace("_", "-")
        if normalized == "all":
            expanded.extend(ALL_METRICS)
        elif normalized in METRIC_GROUPS:
            expanded.extend(METRIC_GROUPS[normalized])
        elif value in ALL_METRICS:
            expanded.append(value)
        else:
            raise ValueError(f"Unsupported metric or group: {value}")
    return list(dict.fromkeys(expanded))


def parse_iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"Invalid date: {value}; expected YYYY-MM-DD") from None


def default_dates(date_from: str | None, date_to: str | None) -> tuple[date, date]:
    yesterday = date.today() - timedelta(days=1)
    start = parse_iso_date(date_from) if date_from else yesterday
    end = parse_iso_date(date_to) if date_to else start
    if start > end:
        raise ValueError("date_from must be on or before date_to")
    return start, end


def analytics_payload(start: date, end: date, metrics: list[str], offset: int) -> dict[str, Any]:
    return {
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "dimension": ["sku"],
        "filters": [],
        "limit": 1000,
        "metrics": metrics,
        "offset": offset,
    }


def extract_result(response: dict[str, Any]) -> dict[str, Any]:
    result = response.get("result", response)
    return result if isinstance(result, dict) else {}


def fetch_metric_batch(
    client: OzonClient,
    start: date,
    end: date,
    metrics: list[str],
) -> tuple[dict[str, dict[str, Any]], dict[str, float], str | None]:
    rows: dict[str, dict[str, Any]] = {}
    totals: dict[str, float] = {}
    timestamp: str | None = None
    offset = 0
    while True:
        response = client.post(ANALYTICS_PATH, analytics_payload(start, end, metrics, offset))
        result = extract_result(response)
        data = result.get("data", []) or []
        raw_totals = result.get("totals", []) or []
        timestamp = str(response.get("timestamp") or timestamp or "") or None
        if len(raw_totals) != len(metrics):
            raise OzonError(422, f"API returned {len(raw_totals)} totals for {len(metrics)} requested metrics")
        for metric, value in zip(metrics, raw_totals):
            totals[metric] = float(value or 0)
        for item in data:
            dimensions = item.get("dimensions") or []
            if not dimensions:
                continue
            sku = str(dimensions[0].get("id", "")).strip()
            values = item.get("metrics") or []
            if not sku or len(values) != len(metrics):
                raise OzonError(422, "API omitted a requested metric from row data")
            row = rows.setdefault(sku, {"sku": sku, "dimension_name": dimensions[0].get("name", "")})
            for metric, value in zip(metrics, values):
                row[metric] = float(value or 0)
        if len(data) < 1000:
            break
        offset += len(data)
    return rows, totals, timestamp


def fetch_analytics(
    client: OzonClient,
    start: date,
    end: date,
    metrics: list[str],
) -> tuple[list[dict[str, Any]], dict[str, float], list[str], list[str], str | None]:
    combined: dict[str, dict[str, Any]] = {}
    totals: dict[str, float] = {}
    unavailable: list[str] = []
    warnings: list[str] = []
    timestamp: str | None = None

    def collect(batch: list[str]) -> None:
        nonlocal timestamp
        try:
            rows, batch_totals, batch_timestamp = fetch_metric_batch(client, start, end, batch)
        except OzonError as error:
            if len(batch) > 1 and (error.status in {400, 401, 403, 422}):
                middle = len(batch) // 2
                collect(batch[:middle])
                collect(batch[middle:])
                return
            unavailable.extend(batch)
            warnings.append(f"{','.join(batch)} unavailable: HTTP {error.status or 'network'} {error}")
            return
        timestamp = batch_timestamp or timestamp
        totals.update(batch_totals)
        for sku, row in rows.items():
            target = combined.setdefault(sku, {"sku": sku, "dimension_name": row.get("dimension_name", "")})
            target.update({metric: row.get(metric, 0) for metric in batch})

    for index in range(0, len(metrics), 12):
        collect(metrics[index:index + 12])
    return list(combined.values()), totals, list(dict.fromkeys(unavailable)), warnings, timestamp


def chunks(values: list[str], size: int) -> Iterable[list[str]]:
    for index in range(0, len(values), size):
        yield values[index:index + size]


def fetch_product_info(client: OzonClient, skus: list[str]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    mapping: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for batch in chunks(skus, 100):
        try:
            response = client.post(PRODUCT_INFO_PATH, {"sku": batch})
        except OzonError as error:
            warnings.append(f"Product metadata unavailable for {len(batch)} SKU: HTTP {error.status or 'network'} {error}")
            continue
        items = response.get("items")
        if items is None:
            items = extract_result(response).get("items", [])
        for item in items or []:
            sku = item.get("sku")
            if not sku:
                for source in item.get("sources") or []:
                    if source.get("sku"):
                        sku = source["sku"]
                        break
            if not sku:
                continue
            model = item.get("model_info") or {}
            status = item.get("statuses") or {}
            mapping[str(sku)] = {
                "product_id": item.get("id"),
                "offer_id": item.get("offer_id", ""),
                "title": item.get("name", ""),
                "model_id": model.get("model_id") or 0,
                "status": status.get("status_name") or status.get("status") or "",
            }
    return mapping, warnings


def enrich_rows(rows: list[dict[str, Any]], products: dict[str, dict[str, Any]], metrics: list[str]) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for raw in rows:
        sku = str(raw["sku"])
        product = products.get(sku, {})
        row = {
            "sku": sku,
            "offer_id": product.get("offer_id", ""),
            "title": product.get("title") or raw.get("dimension_name", ""),
            "product_id": product.get("product_id", ""),
            "model_id": product.get("model_id", 0),
            "status": product.get("status", ""),
        }
        row.update({metric: float(raw.get(metric, 0) or 0) for metric in metrics if metric not in RATE_METRICS})
        recompute_rates(row)
        enriched.append(row)
    return enriched


def ratio(numerator: float, denominator: float) -> float:
    return round(numerator / denominator * 100, 4) if denominator else 0.0


def recompute_rates(row: dict[str, Any]) -> None:
    row["conv_tocart_search"] = ratio(float(row.get("hits_tocart_search", 0)), float(row.get("session_view_search", 0)))
    row["conv_tocart_pdp"] = ratio(float(row.get("hits_tocart_pdp", 0)), float(row.get("session_view_pdp", 0)))
    row["conv_tocart"] = ratio(float(row.get("hits_tocart", 0)), float(row.get("session_view", 0)))
    row["detail_view_rate"] = ratio(float(row.get("hits_view_pdp", 0)), float(row.get("hits_view_search", 0)))
    row["detail_session_rate"] = ratio(float(row.get("session_view_pdp", 0)), float(row.get("session_view_search", 0)))


def aggregate_products(rows: list[dict[str, Any]], metrics: list[str]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        model_id = str(row.get("model_id") or "")
        key = f"model:{model_id}" if model_id and model_id != "0" else f"sku:{row['sku']}"
        groups[key].append(row)
    output: list[dict[str, Any]] = []
    for key, variants in groups.items():
        first = variants[0]
        aggregate: dict[str, Any] = {
            "group_id": key,
            "model_id": first.get("model_id", 0),
            "title": first.get("title", ""),
            "variant_count": len(variants),
            "offer_ids": ", ".join(str(row.get("offer_id", "")) for row in variants if row.get("offer_id")),
        }
        for metric in metrics:
            if metric in RATE_METRICS or metric == "position_search":
                continue
            aggregate[metric] = sum(float(row.get(metric, 0) or 0) for row in variants)
        weights = [float(row.get("hits_view_search", 0) or 0) for row in variants]
        if sum(weights):
            aggregate["position_search"] = sum(
                float(row.get("position_search", 0) or 0) * weight for row, weight in zip(variants, weights)
            ) / sum(weights)
        else:
            positions = [float(row.get("position_search", 0) or 0) for row in variants if row.get("position_search")]
            aggregate["position_search"] = sum(positions) / len(positions) if positions else 0.0
        recompute_rates(aggregate)
        output.append(aggregate)
    return output


def make_overview(totals: dict[str, float]) -> dict[str, float]:
    overview = {metric: float(totals.get(metric, 0) or 0) for metric in ALL_METRICS if metric not in RATE_METRICS}
    recompute_rates(overview)
    return overview


def comparison_ranges(start: date, end: date, mode: str) -> list[tuple[str, date, date]]:
    ranges: list[tuple[str, date, date]] = []
    length = (end - start).days + 1
    if mode in {"previous", "both"}:
        previous_end = start - timedelta(days=1)
        ranges.append(("previous_period", previous_end - timedelta(days=length - 1), previous_end))
    if mode in {"rolling7", "both"}:
        rolling_end = start - timedelta(days=1)
        ranges.append(("previous_7_days", rolling_end - timedelta(days=6), rolling_end))
    return ranges


def sort_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda row: (float(row.get("hits_view", 0)), float(row.get("revenue", 0))), reverse=True)


def display_value(metric: str, value: Any) -> str:
    number = float(value or 0)
    if metric in RATE_METRICS or metric.endswith("_rate"):
        return f"{number:.2f}%"
    if metric in COUNT_METRICS:
        return str(int(round(number)))
    return f"{number:.2f}"


def markdown_report(report: dict[str, Any]) -> str:
    overview = report["overview"]
    lines = [
        f"# Ozon 店铺分析（{report['period']['date_from']} 至 {report['period']['date_to']}）",
        "",
        "| 指标 | 数值 |",
        "|---|---:|",
    ]
    for metric in report["available_metrics"]:
        if metric in RATE_METRICS:
            continue
        lines.append(f"| {METRIC_LABELS.get(metric, metric)} | {display_value(metric, overview.get(metric, 0))} |")
    lines.extend([
        f"| 近似详情访问率（非CTR） | {overview.get('detail_view_rate', 0):.2f}% |",
        "",
        "## 浏览量最高的商品",
        "",
        "| 商品/货号 | 展示 | 详情浏览 | 总浏览 | 加购 | 订单 | 销售额 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    rows = report["product_rows"] if report["grain"] != "sku" else report["sku_rows"]
    for row in sort_rows(rows)[:10]:
        label = row.get("title") or row.get("offer_id") or row.get("group_id") or row.get("sku")
        if row.get("offer_id"):
            label = f"{row['offer_id']} — {label}"
        lines.append(
            f"| {str(label).replace('|', '/')} | {int(row.get('hits_view_search', 0))} | "
            f"{int(row.get('hits_view_pdp', 0))} | {int(row.get('hits_view', 0))} | "
            f"{int(row.get('hits_tocart', 0))} | {int(row.get('ordered_units', 0))} | "
            f"{float(row.get('revenue', 0)):.2f} |"
        )
    if report["unavailable_metrics"]:
        lines.extend(["", "不可用指标：" + ", ".join(report["unavailable_metrics"])])
    if report["warnings"]:
        lines.extend(["", "警告："] + [f"- {warning}" for warning in report["warnings"]])
    return "\n".join(lines) + "\n"


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(key for row in rows for key in row.keys()))
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_excel(path: Path, report: dict[str, Any]) -> None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as error:
        raise RuntimeError("Excel output requires openpyxl; use the bundled workspace Python runtime") from error

    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    workbook.remove(workbook.active)
    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(color="FFFFFF", bold=True)

    def add_sheet(name: str, rows: list[dict[str, Any]]) -> None:
        sheet = workbook.create_sheet(name)
        if not rows:
            sheet.append(["No data"])
            return
        fields = list(dict.fromkeys(key for row in rows for key in row.keys()))
        sheet.append(fields)
        for cell in sheet[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")
        for row in rows:
            sheet.append([row.get(field, "") for field in fields])
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for index, field in enumerate(fields, 1):
            width = max(len(str(field)), *(len(str(row.get(field, ""))) for row in rows[:200]))
            sheet.column_dimensions[get_column_letter(index)].width = min(max(width + 2, 10), 50)

    overview_rows = [
        {"metric": METRIC_LABELS.get(metric, metric), "metric_key": metric, "value": report["overview"].get(metric, 0)}
        for metric in report["available_metrics"] if metric not in RATE_METRICS
    ]
    overview_rows.extend([
        {"metric": "近似详情访问率（非CTR）", "metric_key": "detail_view_rate", "value": report["overview"].get("detail_view_rate", 0)},
        {"metric": "近似详情会话率（非CTR）", "metric_key": "detail_session_rate", "value": report["overview"].get("detail_session_rate", 0)},
    ])
    add_sheet("店铺总览", overview_rows)
    add_sheet("合并商品", sort_rows(report["product_rows"]))
    add_sheet("SKU明细", sort_rows(report["sku_rows"]))
    definitions = [
        {"metric_key": metric, "name": METRIC_LABELS.get(metric, metric), "available": metric in report["available_metrics"]}
        for metric in report["requested_metrics"]
    ]
    add_sheet("指标说明", definitions)
    metadata = [{"key": key, "value": json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value} for key, value in {
        "date_from": report["period"]["date_from"],
        "date_to": report["period"]["date_to"],
        "generated_at": report["generated_at"],
        "api_timestamp": report.get("api_timestamp", ""),
        "grain": report["grain"],
        "unavailable_metrics": report["unavailable_metrics"],
        "warnings": report["warnings"],
        "comparisons": report["comparisons"],
    }.items()]
    add_sheet("查询信息", metadata)
    workbook.save(path)


def build_report(
    client: OzonClient,
    start: date,
    end: date,
    metrics: list[str],
    grain: str,
    compare: str,
) -> dict[str, Any]:
    rows, totals, unavailable, warnings, api_timestamp = fetch_analytics(client, start, end, metrics)
    available = [metric for metric in metrics if metric not in unavailable]
    products, product_warnings = fetch_product_info(client, [str(row["sku"]) for row in rows])
    warnings.extend(product_warnings)
    sku_rows = enrich_rows(rows, products, available)
    product_rows = aggregate_products(sku_rows, available)
    overview = make_overview(totals)
    comparisons: dict[str, Any] = {}
    for label, comparison_start, comparison_end in comparison_ranges(start, end, compare):
        _, comparison_totals, comparison_unavailable, comparison_warnings, _ = fetch_analytics(
            client, comparison_start, comparison_end, available
        )
        comparisons[label] = {
            "date_from": comparison_start.isoformat(),
            "date_to": comparison_end.isoformat(),
            "overview": make_overview(comparison_totals),
            "unavailable_metrics": comparison_unavailable,
        }
        warnings.extend(f"{label}: {warning}" for warning in comparison_warnings)
    return {
        "period": {"date_from": start.isoformat(), "date_to": end.isoformat()},
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "api_timestamp": api_timestamp,
        "grain": grain,
        "requested_metrics": metrics,
        "available_metrics": available,
        "unavailable_metrics": unavailable,
        "warnings": warnings,
        "overview": overview,
        "comparisons": comparisons,
        "product_rows": product_rows,
        "sku_rows": sku_rows,
    }


def command_credentials(args: argparse.Namespace) -> dict[str, Any]:
    project_root = args.project_root.resolve()
    api_key = os.environ.get("OZON_API_KEY") or getpass.getpass("Ozon API key: ")
    if not api_key.strip():
        raise ValueError("API key cannot be empty")
    client = OzonClient(args.client_id, api_key)
    validate_credentials(client)
    ensure_gitignore(project_root)
    path = project_paths(project_root)["credentials"]
    atomic_json_write(path, {"client_id": args.client_id.strip(), "api_key": api_key.strip()}, private=True)
    return {"ok": True, "credentials_file": str(path), "client_id": args.client_id.strip()}


def command_check_access(args: argparse.Namespace) -> dict[str, Any]:
    client_id, api_key = load_credentials(args.project_root.resolve())
    client = OzonClient(client_id, api_key)
    yesterday = date.today() - timedelta(days=1)
    _, _, unavailable, warnings, _ = fetch_analytics(client, yesterday, yesterday, ALL_METRICS)
    return {
        "ok": True,
        "date": yesterday.isoformat(),
        "available_metrics": [metric for metric in ALL_METRICS if metric not in unavailable],
        "unavailable_metrics": unavailable,
        "warnings": warnings,
    }


def command_analyze(args: argparse.Namespace) -> dict[str, Any]:
    project_root = args.project_root.resolve()
    client_id, api_key = load_credentials(project_root)
    client = OzonClient(client_id, api_key)
    start, end = default_dates(args.date_from, args.date_to)
    metrics = expand_metrics(args.metrics)
    report = build_report(client, start, end, metrics, args.grain, args.compare)
    paths = project_paths(project_root)
    runtime_file = paths["runtime"] / "last-analysis.json"
    atomic_json_write(runtime_file, report)
    report["runtime_file"] = str(runtime_file)
    output_dir = Path(args.report_dir).resolve() if args.report_dir else paths["reports"] / end.isoformat()
    if args.output in {"xlsx", "both"}:
        excel_file = output_dir / f"ozon-store-analysis_{start.isoformat()}_{end.isoformat()}.xlsx"
        write_excel(excel_file, report)
        report["excel_file"] = str(excel_file)
    if args.output in {"chat", "both"}:
        markdown_file = output_dir / f"ozon-store-analysis_{start.isoformat()}_{end.isoformat()}.md"
        markdown_file.parent.mkdir(parents=True, exist_ok=True)
        markdown_file.write_text(markdown_report(report), encoding="utf-8")
        report["markdown_file"] = str(markdown_file)
        report["markdown"] = markdown_report(report)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    subparsers = parser.add_subparsers(dest="command", required=True)

    credentials = subparsers.add_parser("credentials", help="Validate and save project credentials")
    credentials.add_argument("--client-id", required=True)
    credentials.set_defaults(func=command_credentials)

    access = subparsers.add_parser("check-access", help="Probe analytics metric access")
    access.set_defaults(func=command_check_access)

    analyze = subparsers.add_parser("analyze", help="Collect analytics and create a report")
    analyze.add_argument("--date-from")
    analyze.add_argument("--date-to")
    analyze.add_argument("--metrics", nargs="+", default=["all"])
    analyze.add_argument("--grain", choices=["spu", "sku", "both"], default="both")
    analyze.add_argument("--output", choices=["chat", "xlsx", "both", "json"], default="chat")
    analyze.add_argument("--compare", choices=["none", "previous", "rolling7", "both"], default="none")
    analyze.add_argument("--report-dir")
    analyze.set_defaults(func=command_analyze)
    return parser


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = build_parser()
    args = parser.parse_args()
    try:
        result = args.func(args)
    except (OzonError, ValueError, RuntimeError, OSError) as error:
        status = error.status if isinstance(error, OzonError) else None
        print(json.dumps({"ok": False, "status": status, "error": str(error)}, ensure_ascii=False, indent=2))
        return 1
    printable = result.copy()
    if "sku_rows" in printable:
        printable["sku_row_count"] = len(printable.pop("sku_rows"))
        printable["product_row_count"] = len(printable.pop("product_rows"))
    print(json.dumps(printable, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
