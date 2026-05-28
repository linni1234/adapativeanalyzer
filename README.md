# Grafana Adaptive Analyzer

Grafana Adaptive Analyzer is a small Flask web app for exploring Adaptive
Metrics recommendation exports. It reads a recommendation JSON file from
`recommendations/`, calculates active series savings, and presents the results
in a Grafana-inspired dashboard UI.

The app is useful when you want to review which metrics can be aggregated, how
many active series each recommendation can save, and whether a recommendation is
safe to apply based on its usage in alerting rules, dashboards, and queries.

## Features

- Loads the newest `*.json` file from `recommendations/` by default.
- Shows the selected active series savings as the main dashboard number.
- Filters recommendations by exact usage counts for:
  - Alerting and recording rules
  - Dashboards
  - Queries
- Shows clickable usage distribution bar charts that can be used as filters.
- Supports searching by metric name or label.
- Sorts recommendations by savings, metric name, or dashboard usage.
- Shows total active series, remaining active series, and savings percentage.
- Provides a click-through detail page for every recommendation.
- Shows dropped labels, kept labels, usage counts, raw JSON, and recording rule
  preview snippets.

## Savings Calculation

Each recommendation row calculates savings as:

```text
current_series_count - recommended_series_count
```

The dashboard then sums the savings for the currently selected recommendations.
The reduction percentage is calculated against a total active series baseline:

```text
selected savings / total active series * 100
```

For example:

```text
10,000 total active series
-2,840 selected savings
= 7,160 remaining active series
= 28.4% savings
```

The total active series baseline is required when the app starts. Set it with
`--total-active-series` or `TOTAL_ACTIVE_SERIES`. After startup, you can still
change it in the UI.

## Requirements

- Python 3.10 or newer
- Flask

Install dependencies from `requirements.txt`.

## Run Locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py --total-active-series 10000
```

Open:

```text
http://127.0.0.1:5000
```

## Command Options

Use a specific JSON file:

```bash
python app.py --data recommendations/recommendations-verbose-all-1779954959377.json --total-active-series 10000
```

Run on another port:

```bash
python app.py --port 5001 --total-active-series 10000
```

Set the total active series baseline:

```bash
python app.py --total-active-series 10000
```

You can also set it with an environment variable:

```bash
TOTAL_ACTIVE_SERIES=10000 python app.py
```

## JSON Input

The app expects the recommendation file to contain a JSON array. Each item can
include fields like:

```json
{
  "metric": "example_metric_total",
  "drop_labels": ["instance", "pod"],
  "kept_labels": ["cluster", "namespace"],
  "aggregations": ["sum", "sum:counter"],
  "recommended_action": "add",
  "usages_in_rules": 0,
  "usages_in_queries": 0,
  "usages_in_dashboards": 0,
  "current_series_count": 1000,
  "recommended_series_count": 120
}
```

The app also supports fallback series fields from the export:

- `raw_series_count`
- `total_series_before_aggregation`
- `total_series_after_aggregation`

## Project Structure

```text
.
├── app.py
├── requirements.txt
├── recommendations/
├── static/
│   └── styles.css
├── templates/
│   ├── index.html
│   └── rule.html
└── LICENSE
```

## License

This project is licensed under the MIT License. See `LICENSE` for details.
