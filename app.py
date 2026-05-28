#!/usr/bin/env python3
"""Flask UI for Adaptive Metrics recommendation JSON exports."""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

from flask import Flask, abort, render_template, request, url_for


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_PATH = BASE_DIR / "recommendations"

USAGE_FILTERS = {
    "rules_usage": {
        "field": "usages_in_rules",
        "label": "Alerting and recording rules",
        "default": 0,
    },
    "dashboards_usage": {
        "field": "usages_in_dashboards",
        "label": "Dashboards",
        "default": 0,
    },
    "queries_usage": {
        "field": "usages_in_queries",
        "label": "Queries",
        "default": 0,
    },
}

SORTS = {
    "saved_desc": "Most active series saved",
    "saved_asc": "Least active series saved",
    "metric_asc": "Metric name",
    "dashboards_desc": "Most dashboard usage",
}


def find_recommendations_file(path: Path) -> Path:
    """Return a JSON file, accepting either a file or a directory."""
    if path.is_file():
        return path

    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist")

    candidates = sorted(
        path.glob("*.json"),
        key=lambda candidate: candidate.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(f"No JSON files found in {path}")
    return candidates[0]


def as_int(value: Any, fallback: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def first_int(row: dict[str, Any], keys: tuple[str, ...]) -> int:
    for key in keys:
        if row.get(key) is not None:
            return as_int(row.get(key))
    return 0


def as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if value in (None, ""):
        return []
    return [str(value)]


def normalize_recommendation(row: dict[str, Any], index: int) -> dict[str, Any]:
    before = first_int(
        row,
        ("current_series_count", "raw_series_count", "total_series_before_aggregation"),
    )
    after = first_int(
        row,
        ("recommended_series_count", "total_series_after_aggregation"),
    )
    saved = max(before - after, 0)
    reduction_percent = (saved / before * 100) if before else 0

    return {
        "id": index,
        "metric": str(row.get("metric") or f"metric_{index}"),
        "recommended_action": str(row.get("recommended_action") or "add"),
        "drop_labels": as_list(row.get("drop_labels")),
        "kept_labels": as_list(row.get("kept_labels")),
        "aggregations": as_list(row.get("aggregations")),
        "usages_in_rules": as_int(row.get("usages_in_rules")),
        "usages_in_dashboards": as_int(row.get("usages_in_dashboards")),
        "usages_in_queries": as_int(row.get("usages_in_queries")),
        "series_before": before,
        "series_after": after,
        "series_saved": saved,
        "reduction_percent": reduction_percent,
        "raw": row,
    }


def load_recommendations(data_path: Path) -> tuple[Path, list[dict[str, Any]]]:
    source_file = find_recommendations_file(data_path)
    with source_file.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if not isinstance(payload, list):
        raise ValueError("Recommendation JSON must contain a list of recommendation objects")

    recommendations = [
        normalize_recommendation(row, index)
        for index, row in enumerate(payload)
        if isinstance(row, dict)
    ]
    return source_file, recommendations


def usage_options(
    recommendations: list[dict[str, Any]],
    field: str,
) -> list[dict[str, int]]:
    counts = Counter(as_int(row.get(field)) for row in recommendations)
    return [{"value": value, "count": counts[value]} for value in sorted(counts)]


def default_usage_value(
    options: list[dict[str, int]],
    preferred_default: int,
) -> str:
    values = {option["value"] for option in options}
    if preferred_default in values:
        return str(preferred_default)
    return ""


def parse_usage_filters(
    recommendations: list[dict[str, Any]],
) -> dict[str, str]:
    filters: dict[str, str] = {}
    for filter_name, config in USAGE_FILTERS.items():
        if filter_name in request.args:
            filters[filter_name] = request.args.get(filter_name, "").strip()
            continue

        options = usage_options(recommendations, config["field"])
        filters[filter_name] = default_usage_value(options, config["default"])

    return filters


def filter_recommendations(
    recommendations: list[dict[str, Any]],
    filters: dict[str, str],
    ignored_filter: str | None = None,
) -> list[dict[str, Any]]:
    filtered = recommendations

    for filter_name, raw_value in filters.items():
        if filter_name == ignored_filter or raw_value == "":
            continue
        try:
            expected_value = int(raw_value)
        except ValueError:
            continue

        field = USAGE_FILTERS[filter_name]["field"]
        filtered = [
            recommendation
            for recommendation in filtered
            if recommendation.get(field) == expected_value
        ]

    search = request.args.get("search", "").strip().lower()
    if search:
        filtered = [
            recommendation
            for recommendation in filtered
            if search in recommendation["metric"].lower()
            or any(search in label.lower() for label in recommendation["drop_labels"])
            or any(search in label.lower() for label in recommendation["kept_labels"])
        ]

    return filtered


def sort_recommendations(
    recommendations: list[dict[str, Any]],
    sort_key: str,
) -> list[dict[str, Any]]:
    if sort_key == "saved_asc":
        return sorted(recommendations, key=lambda row: row["series_saved"])
    if sort_key == "metric_asc":
        return sorted(recommendations, key=lambda row: row["metric"])
    if sort_key == "dashboards_desc":
        return sorted(
            recommendations,
            key=lambda row: (row["usages_in_dashboards"], row["series_saved"]),
            reverse=True,
        )
    return sorted(recommendations, key=lambda row: row["series_saved"], reverse=True)


def inferred_total_active_series(recommendations: list[dict[str, Any]]) -> int:
    return sum(row["series_before"] for row in recommendations)


def parse_total_active_series(
    recommendations: list[dict[str, Any]],
    startup_total_active_series: int,
) -> tuple[int, str]:
    inferred_total = inferred_total_active_series(recommendations)
    configured_total = str(startup_total_active_series)

    if "total_series" in request.args:
        configured_total = request.args.get("total_series", "")

    total_active_series = as_int(
        configured_total,
        fallback=startup_total_active_series,
    )
    total_active_series = max(total_active_series, inferred_total, 0)
    return total_active_series, str(total_active_series)


def summarize(
    recommendations: list[dict[str, Any]],
    total_active_series: int,
) -> dict[str, Any]:
    selected_before = sum(row["series_before"] for row in recommendations)
    selected_after = sum(row["series_after"] for row in recommendations)
    saved = sum(row["series_saved"] for row in recommendations)
    drop_labels = sum(len(row["drop_labels"]) for row in recommendations)
    selected = len(recommendations)
    remaining_active_series = max(total_active_series - saved, 0)

    return {
        "selected": selected,
        "total_active_series": total_active_series,
        "remaining_active_series": remaining_active_series,
        "selected_series_before": selected_before,
        "selected_series_after": selected_after,
        "series_saved": saved,
        "reduction_percent": (saved / total_active_series * 100)
        if total_active_series
        else 0,
        "drop_labels": drop_labels,
        "average_drop_labels": (drop_labels / selected) if selected else 0,
    }


def filter_cards(
    recommendations: list[dict[str, Any]],
    filters: dict[str, str],
) -> list[dict[str, Any]]:
    cards = []
    for filter_name, config in USAGE_FILTERS.items():
        selected = filters.get(filter_name, "")
        compatible = len(
            filter_recommendations(
                recommendations,
                filters,
                ignored_filter=filter_name,
            )
        )

        if selected != "":
            try:
                expected_value = int(selected)
            except ValueError:
                expected_value = None

            if expected_value is not None:
                compatible = sum(
                    1
                    for recommendation in filter_recommendations(
                        recommendations,
                        filters,
                        ignored_filter=filter_name,
                    )
                    if recommendation[config["field"]] == expected_value
                )

        cards.append(
            {
                "name": filter_name,
                "field": config["field"],
                "label": config["label"],
                "selected": selected,
                "compatible": compatible,
                "options": usage_options(recommendations, config["field"]),
            }
        )
    return cards


def query_url(query_args: dict[str, str], **overrides: str) -> str:
    updated_args = {key: value for key, value in query_args.items()}
    updated_args.update(overrides)
    return url_for("index", **updated_args)


def usage_chart_cards(
    recommendations: list[dict[str, Any]],
    filters: dict[str, str],
    query_args: dict[str, str],
) -> list[dict[str, Any]]:
    charts = []
    for filter_name, config in USAGE_FILTERS.items():
        selected = filters.get(filter_name, "")
        compatible_recommendations = filter_recommendations(
            recommendations,
            filters,
            ignored_filter=filter_name,
        )
        counts = Counter(
            recommendation[config["field"]]
            for recommendation in compatible_recommendations
        )
        savings_by_usage: dict[int, int] = {}
        for recommendation in compatible_recommendations:
            usage_value = recommendation[config["field"]]
            savings_by_usage[usage_value] = (
                savings_by_usage.get(usage_value, 0)
                + recommendation["series_saved"]
            )

        max_count = max(counts.values(), default=0)
        bars = []
        for usage_value in sorted(counts):
            count = counts[usage_value]
            width = (count / max_count * 100) if max_count else 0
            selected_bar = selected == str(usage_value)
            bars.append(
                {
                    "value": usage_value,
                    "count": count,
                    "series_saved": savings_by_usage.get(usage_value, 0),
                    "width": max(width, 3) if count else 0,
                    "selected": selected_bar,
                    "href": query_url(
                        query_args,
                        **{filter_name: "" if selected_bar else str(usage_value)},
                    ),
                }
            )

        charts.append(
            {
                "name": filter_name,
                "label": config["label"],
                "selected": selected,
                "total": len(compatible_recommendations),
                "bars": bars,
                "clear_href": query_url(query_args, **{filter_name: ""}),
            }
        )
    return charts


def sanitize_record_name(metric: str, aggregation: str) -> str:
    cleaned_aggregation = aggregation.replace(":", "_").replace(" ", "_")
    return f"adaptive:{metric}:{cleaned_aggregation}"


def promql_expression(metric: str, aggregation: str, drop_labels: list[str]) -> str:
    without_clause = f' without ({", ".join(drop_labels)})' if drop_labels else ""

    if ":" in aggregation:
        function_name, kind = aggregation.split(":", 1)
        if kind == "counter":
            return f"{function_name}{without_clause}(rate({metric}[5m]))"

    return f"{aggregation}{without_clause}({metric})"


def promql_snippets(recommendation: dict[str, Any]) -> list[dict[str, str]]:
    snippets = []
    for aggregation in recommendation["aggregations"]:
        snippets.append(
            {
                "aggregation": aggregation,
                "record": sanitize_record_name(recommendation["metric"], aggregation),
                "expr": promql_expression(
                    recommendation["metric"],
                    aggregation,
                    recommendation["drop_labels"],
                ),
            }
        )
    return snippets


def format_int(value: Any) -> str:
    return f"{as_int(value):,}"


def format_percent(value: Any) -> str:
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return "0.0%"


def create_app(
    data_path: Path | None = None,
    startup_total_active_series: int | None = None,
) -> Flask:
    if startup_total_active_series is None:
        startup_total_active_series = required_total_active_series(None)

    app = Flask(__name__)
    source_file, recommendations = load_recommendations(data_path or DEFAULT_DATA_PATH)
    by_id = {recommendation["id"]: recommendation for recommendation in recommendations}

    app.config["SOURCE_FILE"] = source_file
    app.config["RECOMMENDATIONS"] = recommendations
    app.config["RECOMMENDATIONS_BY_ID"] = by_id
    app.config["STARTUP_TOTAL_ACTIVE_SERIES"] = startup_total_active_series

    app.jinja_env.filters["fmt_int"] = format_int
    app.jinja_env.filters["fmt_percent"] = format_percent

    @app.get("/")
    def index() -> str:
        all_recommendations = app.config["RECOMMENDATIONS"]
        filters = parse_usage_filters(all_recommendations)
        sort_key = request.args.get("sort", "saved_desc")
        if sort_key not in SORTS:
            sort_key = "saved_desc"

        filtered = filter_recommendations(all_recommendations, filters)
        sorted_recommendations = sort_recommendations(filtered, sort_key)
        total_active_series, total_series_value = parse_total_active_series(
            all_recommendations,
            app.config["STARTUP_TOTAL_ACTIVE_SERIES"],
        )
        query_args = request.args.to_dict(flat=True)
        for filter_name, selected in filters.items():
            query_args.setdefault(filter_name, selected)
        query_args.setdefault("sort", sort_key)
        query_args.setdefault("total_series", total_series_value)

        return render_template(
            "index.html",
            recommendations=sorted_recommendations,
            summary=summarize(sorted_recommendations, total_active_series),
            all_count=len(all_recommendations),
            filter_cards=filter_cards(all_recommendations, filters),
            usage_charts=usage_chart_cards(
                all_recommendations,
                filters,
                query_args,
            ),
            filters=filters,
            search=request.args.get("search", ""),
            sort_key=sort_key,
            sorts=SORTS,
            query_args=query_args,
            total_series_value=total_series_value,
            source_file=app.config["SOURCE_FILE"],
        )

    @app.get("/rule/<int:rule_id>")
    def rule_detail(rule_id: int) -> str:
        recommendation = app.config["RECOMMENDATIONS_BY_ID"].get(rule_id)
        if recommendation is None:
            abort(404)

        back_args = {
            key: value
            for key, value in request.args.to_dict(flat=True).items()
            if key in USAGE_FILTERS or key in {"search", "sort", "total_series"}
        }

        return render_template(
            "rule.html",
            recommendation=recommendation,
            snippets=promql_snippets(recommendation),
            back_url=url_for("index", **back_args),
            source_file=app.config["SOURCE_FILE"],
        )

    return app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Analyze Adaptive Metrics recommendation JSON in a Flask UI.",
    )
    parser.add_argument(
        "--data",
        default=os.environ.get("RECOMMENDATIONS_FILE", str(DEFAULT_DATA_PATH)),
        help="Recommendation JSON file or directory. Defaults to ./recommendations.",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("FLASK_RUN_HOST", "127.0.0.1"),
        help="Host for the Flask development server.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "5000")),
        help="Port for the Flask development server.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Run Flask in debug mode.",
    )
    parser.add_argument(
        "--total-active-series",
        type=int,
        default=None,
        help=(
            "Total active series baseline used for savings percent. "
            "Can also be set with TOTAL_ACTIVE_SERIES or the UI input."
        ),
    )
    return parser.parse_args()


def required_total_active_series(cli_value: int | None) -> int:
    configured_value = (
        str(cli_value)
        if cli_value is not None
        else os.environ.get("TOTAL_ACTIVE_SERIES")
    )

    if configured_value is None or configured_value.strip() == "":
        raise ValueError(
            "total active series is required. Start with "
            "--total-active-series 10000 or TOTAL_ACTIVE_SERIES=10000."
        )

    total_active_series = as_int(configured_value, fallback=-1)
    if total_active_series <= 0:
        raise ValueError("total active series must be a positive integer.")

    return total_active_series


def main() -> None:
    args = parse_args()
    try:
        startup_total_active_series = required_total_active_series(
            args.total_active_series
        )
    except ValueError as error:
        raise SystemExit(f"Error: {error}") from error

    app = create_app(
        Path(args.data).expanduser().resolve(),
        startup_total_active_series=startup_total_active_series,
    )
    app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
