import csv
import json
from pathlib import Path
from datetime import datetime, timezone


STATUS_RANK = {
    "PASS": 0,
    "WARN": 1,
    "FAIL": 2
}

FAILURE_RATE_THRESHOLD = 50.0
AT_RISK_THRESHOLD = 20.0
MIN_RECURRING_FAILURES = 2


def load_quality_history(history_path):
    """Load and validate archived quality reports."""
    path = Path(history_path)

    if not path.exists():
        raise FileNotFoundError(f"History file not found: {path}")

    with path.open("r", encoding="utf-8") as file:
        history = json.load(file)

    if not isinstance(history, list):
        raise ValueError("Quality history must contain a list.")

    for entry in history:
        if not isinstance(entry, dict):
            raise ValueError("Each history entry must be a dictionary.")

        if "archived_at_utc" not in entry or "report" not in entry:
            raise ValueError("History entry is missing required fields.")

        if not isinstance(entry["report"], dict):
            raise ValueError("Report must be a dictionary.")

    return history


def calculate_quality_score(checks):
    """Calculate a percentage-based score from check statuses."""
    if not checks:
        return None

    scores = {
        "PASS": 100,
        "WARN": 50,
        "FAIL": 0
    }

    total_score = 0

    for check in checks:
        status = check.get("status", "").upper()

        if status not in scores:
            raise ValueError(f"Unknown check status: {status}")

        total_score += scores[status]

    return round(total_score / len(checks), 2)


def compare_check_statuses(previous_checks, current_checks):
    """Compare individual validation check statuses between reports."""

    def build_check_map(checks):
        check_map = {}

        for check in checks:
            name = check.get("name")
            status = check.get("status", "").upper()

            if not name:
                raise ValueError("Every check must have a name.")

            if name in check_map:
                raise ValueError(f"Duplicate check name: {name}")

            if status not in STATUS_RANK:
                raise ValueError(f"Unknown check status: {status}")

            check_map[name] = status

        return check_map

    previous = build_check_map(previous_checks)
    current = build_check_map(current_checks)

    changes = []

    for name in current:
        current_status = current[name]
        previous_status = previous.get(name)

        if previous_status is None:
            change = "NEW"
        elif current_status == previous_status:
            change = "UNCHANGED"
        elif STATUS_RANK[current_status] > STATUS_RANK[previous_status]:
            change = "REGRESSED"
        else:
            change = "IMPROVED"

        changes.append({
            "check_name": name,
            "previous_status": previous_status,
            "current_status": current_status,
            "change": change
        })

    for name in previous:
        if name not in current:
            changes.append({
                "check_name": name,
                "previous_status": previous[name],
                "current_status": None,
                "change": "MISSING"
            })

    return changes


def analyze_check_history(history):
    """Calculate historical statistics for each validation check."""
    analytics = {}

    for entry in history:
        report = entry.get("report", {})
        checks = report.get("checks", [])

        if not isinstance(checks, list):
            raise ValueError("Report checks must be a list.")

        seen_checks = set()

        for check in checks:
            name = check.get("name")
            status = check.get("status", "").upper()

            if not name:
                raise ValueError("Every check must have a name.")

            if name in seen_checks:
                raise ValueError(f"Duplicate check name: {name}")

            seen_checks.add(name)

            if status not in STATUS_RANK:
                raise ValueError(f"Unknown check status: {status}")

            if name not in analytics:
                analytics[name] = {
                    "total_runs": 0,
                    "pass_count": 0,
                    "warn_count": 0,
                    "fail_count": 0,
                    "success_rate": 0.0,
                    "failure_rate": 0.0
                }

            stats = analytics[name]
            stats["total_runs"] += 1

            if status == "PASS":
                stats["pass_count"] += 1
            elif status == "WARN":
                stats["warn_count"] += 1
            elif status == "FAIL":
                stats["fail_count"] += 1

    for stats in analytics.values():
        total = stats["total_runs"]

        stats["success_rate"] = round(
            (stats["pass_count"] / total) * 100,
            2
        )

        stats["failure_rate"] = round(
            (stats["fail_count"] / total) * 100,
            2
        )

    return analytics


def identify_recurring_failures(check_analytics):
    """Identify checks with repeated and high-frequency failures."""
    recurring_failures = []

    for name, stats in check_analytics.items():
        failure_rate = stats["failure_rate"]
        fail_count = stats["fail_count"]

        if (
            fail_count >= MIN_RECURRING_FAILURES
            and failure_rate >= FAILURE_RATE_THRESHOLD
        ):
            classification = "RECURRING_FAILURE"

        elif failure_rate >= AT_RISK_THRESHOLD:
            classification = "AT_RISK"

        else:
            classification = "HEALTHY"

        stats["classification"] = classification

        if classification == "RECURRING_FAILURE":
            recurring_failures.append({
                "check_name": name,
                "total_runs": stats["total_runs"],
                "fail_count": fail_count,
                "failure_rate": failure_rate,
                "classification": classification
            })

    recurring_failures.sort(
        key=lambda item: (
            -item["failure_rate"],
            -item["fail_count"],
            item["check_name"]
        )
    )

    return recurring_failures


def analyze_quality_trends(history):
    """Analyze quality metrics across archived reports chronologically."""

    history = sorted(
        history,
        key=lambda entry: entry["archived_at_utc"]
    )

    snapshots = []
    previous_checks = None

    for entry in history:
        report = entry["report"]

        dataset = report.get("dataset", {})
        summary = report.get("summary", {})
        checks = report.get("checks", [])

        if not isinstance(checks, list):
            raise ValueError("Report checks must be a list.")

        statuses = [
            check.get("status", "").upper()
            for check in checks
        ]

        for status in statuses:
            if status not in STATUS_RANK:
                raise ValueError(f"Unknown check status: {status}")

        timestamp = entry["archived_at_utc"]

        datetime.fromisoformat(timestamp.replace("Z", "+00:00"))

        snapshot = {
            "timestamp": timestamp,
            "overall_status": summary.get(
                "overall_status", "UNKNOWN"
            ),
            "total_records": dataset.get("total_records", 0),
            "unique_devices": dataset.get("unique_devices", 0),
            "pass_count": statuses.count("PASS"),
            "warn_count": statuses.count("WARN"),
            "fail_count": statuses.count("FAIL"),
            "quality_score": calculate_quality_score(checks),
            "check_changes": []
        }

        if previous_checks is not None:
            snapshot["check_changes"] = compare_check_statuses(
                previous_checks,
                checks
            )

        previous_checks = checks
        snapshots.append(snapshot)

    regression_count = 0
    consecutive_regressions = 0
    max_regression_streak = 0

    for index, current in enumerate(snapshots):
        current["record_growth_percent"] = None
        current["is_regression"] = False

        if index == 0:
            continue

        previous = snapshots[index - 1]
        previous_records = previous["total_records"]

        if previous_records:
            growth = (
                (current["total_records"] - previous_records)
                / previous_records
            ) * 100

            current["record_growth_percent"] = round(growth, 2)

        previous_status = previous["overall_status"]
        current_status = current["overall_status"]

        if (
            previous_status in STATUS_RANK
            and current_status in STATUS_RANK
            and STATUS_RANK[current_status] > STATUS_RANK[previous_status]
        ):
            current["is_regression"] = True
            regression_count += 1
            consecutive_regressions += 1
        else:
            consecutive_regressions = 0

        max_regression_streak = max(
            max_regression_streak,
            consecutive_regressions
        )

    check_analytics = analyze_check_history(history)

    recurring_failures = identify_recurring_failures(
        check_analytics
    )

    return {
        "total_snapshots": len(snapshots),
        "regression_count": regression_count,
        "max_regression_streak": max_regression_streak,
        "check_analytics": check_analytics,
        "recurring_failures": recurring_failures,
        "snapshots": snapshots
    }


def summarize_quality_trends(trend_data):
    """Generate an overall summary of historical quality."""
    snapshots = trend_data["snapshots"]

    if not snapshots:
        return {
            "message": "No historical quality reports available."
        }

    valid_scores = [
        snapshot for snapshot in snapshots
        if snapshot["quality_score"] is not None
    ]

    status_distribution = {
        "PASS": 0,
        "WARN": 0,
        "FAIL": 0
    }

    for snapshot in snapshots:
        status = snapshot["overall_status"]

        if status in status_distribution:
            status_distribution[status] += 1

    best_report = None
    worst_report = None

    if valid_scores:
        best_report = max(
            valid_scores,
            key=lambda item: item["quality_score"]
        )

        worst_report = min(
            valid_scores,
            key=lambda item: item["quality_score"]
        )

    check_analytics = trend_data.get("check_analytics", {})

    most_failing_check = None

    if check_analytics:
        candidate = max(
            check_analytics.items(),
            key=lambda item: item[1]["fail_count"]
        )

        if candidate[1]["fail_count"] > 0:
            most_failing_check = {
                "check_name": candidate[0],
                "fail_count": candidate[1]["fail_count"]
            }

    recurring_failures = trend_data.get(
        "recurring_failures", []
    )

    return {
        "total_snapshots": len(snapshots),
        "status_distribution": status_distribution,
        "regression_count": trend_data["regression_count"],
        "max_regression_streak": trend_data["max_regression_streak"],
        "best_quality_score": (
            best_report["quality_score"] if best_report else None
        ),
        "best_quality_timestamp": (
            best_report["timestamp"] if best_report else None
        ),
        "worst_quality_score": (
            worst_report["quality_score"] if worst_report else None
        ),
        "worst_quality_timestamp": (
            worst_report["timestamp"] if worst_report else None
        ),
        "most_failing_check": most_failing_check,
        "recurring_failure_count": len(recurring_failures),
        "recurring_failures": recurring_failures
    }


def generate_trend_report(history_path, output_path):
    """Generate and save the historical quality trend report."""
    history = load_quality_history(history_path)

    trend_data = analyze_quality_trends(history)
    summary = summarize_quality_trends(trend_data)

    output = {
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "summary": summary,
        "check_analytics": trend_data["check_analytics"],
        "recurring_failures": trend_data["recurring_failures"],
        "trends": trend_data["snapshots"]
    }

    output_file = Path(output_path)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    with output_file.open("w", encoding="utf-8") as file:
        json.dump(output, file, indent=4)

    return output

def export_snapshot_trends_csv(trend_data, output_path):
    """
    Export historical snapshot trends to a CSV file.

    Each row represents one historical quality-validation run.
    """
    snapshots = trend_data.get("snapshots", [])

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "timestamp",
        "quality_score",
        "overall_status",
        "total_records",
        "unique_devices",
        "is_regression",
        "record_growth_percent"
    ]

    with output_path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()

        for snapshot in snapshots:
            writer.writerow({
                "timestamp": snapshot.get("timestamp"),
                "quality_score": snapshot.get("quality_score"),
                "overall_status": snapshot.get("overall_status"),
                "total_records": snapshot.get("total_records"),
                "unique_devices": snapshot.get("unique_devices"),
                "is_regression": snapshot.get("is_regression"),
                "record_growth_percent": snapshot.get(
                    "record_growth_percent"
                )
            })

    return output_path


def export_check_analytics_csv(trend_data, output_path):
    """
    Export per-check historical analytics to a CSV file.

    Each row represents one validation check.
    """
    check_analytics = trend_data.get("check_analytics", {})

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "check_name",
        "total_runs",
        "pass_count",
        "warn_count",
        "fail_count",
        "success_rate",
        "failure_rate",
        "classification"
    ]

    with output_path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()

        for check_name, stats in sorted(check_analytics.items()):
            writer.writerow({
                "check_name": check_name,
                "total_runs": stats.get("total_runs"),
                "pass_count": stats.get("pass_count"),
                "warn_count": stats.get("warn_count"),
                "fail_count": stats.get("fail_count"),
                "success_rate": stats.get("success_rate"),
                "failure_rate": stats.get("failure_rate"),
                "classification": stats.get("classification")
            })

    return output_path


def export_recurring_failures_csv(trend_data, output_path):
    """
    Export recurring data quality failures to a CSV file.

    Each row represents one recurring validation failure.
    """
    recurring_failures = trend_data.get("recurring_failures", [])

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "check_name",
        "total_runs",
        "fail_count",
        "failure_rate",
        "classification"
    ]

    with output_path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()

        for failure in recurring_failures:
            writer.writerow({
                "check_name": failure.get("check_name"),
                "total_runs": failure.get("total_runs"),
                "fail_count": failure.get("fail_count"),
                "failure_rate": failure.get("failure_rate"),
                "classification": failure.get("classification")
            })

    return output_path

def export_quality_summary_csv(summary, output_path):
    """Export overall quality summary metrics to a CSV file."""

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    status_distribution = summary.get("status_distribution", {})
    most_failing_check = summary.get("most_failing_check") or {}

    row = {
        "total_snapshots": summary.get("total_snapshots"),
        "pass_count": status_distribution.get("PASS", 0),
        "warn_count": status_distribution.get("WARN", 0),
        "fail_count": status_distribution.get("FAIL", 0),
        "regression_count": summary.get("regression_count"),
        "max_regression_streak": summary.get("max_regression_streak"),
        "best_quality_score": summary.get("best_quality_score"),
        "best_quality_timestamp": summary.get("best_quality_timestamp"),
        "worst_quality_score": summary.get("worst_quality_score"),
        "worst_quality_timestamp": summary.get("worst_quality_timestamp"),
        "most_failing_check": most_failing_check.get("check_name"),
        "most_failing_check_count": most_failing_check.get("fail_count"),
        "recurring_failure_count": summary.get("recurring_failure_count")
    }

    with output_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=row.keys())
        writer.writeheader()
        writer.writerow(row)

    return output_path


if __name__ == "__main__":
    result = generate_trend_report(
        "data/quality_history.json",
        "data/quality_trend_report.json"
    )

    print("Quality trend report generated successfully.")
    print(json.dumps(result["summary"], indent=4))
