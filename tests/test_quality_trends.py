
import csv
import json
import pytest

from quality_trends import (
    load_quality_history,
    calculate_quality_score,
    compare_check_statuses,
    analyze_check_history,
    analyze_quality_trends,
    summarize_quality_trends,
    generate_trend_report,
    export_snapshot_trends_csv,
    export_check_analytics_csv,
    export_recurring_failures_csv,
    export_quality_summary_csv,
)


@pytest.fixture
def sample_history():
    return [
        {
            "archived_at_utc": "2026-12-10T10:00:00+00:00",
            "report": {
                "dataset": {
                    "total_records": 1000,
                    "unique_devices": 100,
                },
                "summary": {"overall_status": "PASS"},
                "checks": [
                    {"name": "missing_values", "status": "PASS"},
                    {"name": "duplicates", "status": "PASS"},
                    {"name": "coordinates", "status": "PASS"},
                ],
            },
        },
        {
            "archived_at_utc": "2026-12-11T10:00:00+00:00",
            "report": {
                "dataset": {
                    "total_records": 1500,
                    "unique_devices": 120,
                },
                "summary": {"overall_status": "WARN"},
                "checks": [
                    {"name": "missing_values", "status": "PASS"},
                    {"name": "duplicates", "status": "WARN"},
                    {"name": "coordinates", "status": "PASS"},
                ],
            },
        },
        {
            "archived_at_utc": "2026-12-12T10:00:00+00:00",
            "report": {
                "dataset": {
                    "total_records": 2000,
                    "unique_devices": 150,
                },
                "summary": {"overall_status": "FAIL"},
                "checks": [
                    {"name": "missing_values", "status": "FAIL"},
                    {"name": "duplicates", "status": "WARN"},
                    {"name": "coordinates", "status": "PASS"},
                ],
            },
        },
    ]


# ============================================================
# QUALITY SCORE TESTS
# ============================================================

def test_quality_score_all_pass():
    checks = [{"status": "PASS"}, {"status": "PASS"}]
    assert calculate_quality_score(checks) == 100


def test_quality_score_mixed_statuses():
    checks = [
        {"status": "PASS"},
        {"status": "WARN"},
        {"status": "FAIL"},
    ]
    assert calculate_quality_score(checks) == pytest.approx(50, abs=0.01)


def test_quality_score_empty_checks():
    assert calculate_quality_score([]) is None


def test_quality_score_invalid_status():
    with pytest.raises(ValueError):
        calculate_quality_score([{"status": "UNKNOWN"}])


# ============================================================
# HISTORY LOADING TESTS
# ============================================================

def test_load_quality_history(tmp_path, sample_history):
    history_file = tmp_path / "history.json"
    history_file.write_text(json.dumps(sample_history), encoding="utf-8")

    result = load_quality_history(history_file)

    assert len(result) == 3
    assert result[0]["report"]["summary"]["overall_status"] == "PASS"


def test_load_missing_history_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_quality_history(tmp_path / "missing.json")


def test_load_invalid_history_structure(tmp_path):
    history_file = tmp_path / "invalid.json"
    history_file.write_text(
        json.dumps({"report": "invalid"}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        load_quality_history(history_file)


# ============================================================
# TREND ANALYSIS TESTS
# ============================================================

def test_analyze_snapshot_count(sample_history):
    result = analyze_quality_trends(sample_history)

    assert result["total_snapshots"] == 3
    assert len(result["snapshots"]) == 3


def test_dataset_growth_calculation(sample_history):
    result = analyze_quality_trends(sample_history)
    snapshots = result["snapshots"]

    assert snapshots[0]["record_growth_percent"] is None
    assert snapshots[1]["record_growth_percent"] == 50.0
    assert snapshots[2]["record_growth_percent"] == pytest.approx(
        33.33, abs=0.01
    )


def test_regression_detection(sample_history):
    result = analyze_quality_trends(sample_history)

    assert result["regression_count"] == 2
    assert result["max_regression_streak"] == 2

    snapshots = result["snapshots"]

    assert snapshots[0]["is_regression"] is False
    assert snapshots[1]["is_regression"] is True
    assert snapshots[2]["is_regression"] is True


def test_best_and_worst_quality_scores(sample_history):
    trend_data = analyze_quality_trends(sample_history)
    summary = summarize_quality_trends(trend_data)

    assert summary["best_quality_score"] == 100
    assert summary["worst_quality_score"] == pytest.approx(50, abs=0.01)


def test_status_distribution(sample_history):
    trend_data = analyze_quality_trends(sample_history)
    summary = summarize_quality_trends(trend_data)

    assert summary["status_distribution"] == {
        "PASS": 1,
        "WARN": 1,
        "FAIL": 1,
    }


def test_empty_trend_summary():
    trend_data = {
        "snapshots": [],
        "regression_count": 0,
        "max_regression_streak": 0,
    }

    summary = summarize_quality_trends(trend_data)
    assert "message" in summary


def test_generate_trend_report(tmp_path, sample_history):
    history_file = tmp_path / "history.json"
    output_file = tmp_path / "output" / "trend_report.json"

    history_file.write_text(json.dumps(sample_history), encoding="utf-8")

    result = generate_trend_report(history_file, output_file)

    assert output_file.exists()
    assert result["summary"]["total_snapshots"] == 3

    saved_report = json.loads(
        output_file.read_text(encoding="utf-8")
    )

    assert len(saved_report["trends"]) == 3


# ============================================================
# CHECK-LEVEL REGRESSION DETECTION TESTS
# ============================================================

def test_check_regression():
    previous = [{"name": "duplicates", "status": "PASS"}]
    current = [{"name": "duplicates", "status": "FAIL"}]

    result = compare_check_statuses(previous, current)

    assert result[0]["change"] == "REGRESSED"


def test_check_improvement():
    previous = [{"name": "duplicates", "status": "FAIL"}]
    current = [{"name": "duplicates", "status": "PASS"}]

    result = compare_check_statuses(previous, current)

    assert result[0]["change"] == "IMPROVED"


def test_check_unchanged():
    previous = [{"name": "duplicates", "status": "PASS"}]
    current = [{"name": "duplicates", "status": "PASS"}]

    result = compare_check_statuses(previous, current)

    assert result[0]["change"] == "UNCHANGED"


def test_new_check_detection():
    previous = [{"name": "duplicates", "status": "PASS"}]
    current = [
        {"name": "duplicates", "status": "PASS"},
        {"name": "coordinates", "status": "PASS"},
    ]

    result = compare_check_statuses(previous, current)

    new_changes = [
        item for item in result if item["change"] == "NEW"
    ]

    assert len(new_changes) == 1
    assert new_changes[0]["check_name"] == "coordinates"


def test_missing_check_detection():
    previous = [
        {"name": "duplicates", "status": "PASS"},
        {"name": "coordinates", "status": "PASS"},
    ]
    current = [{"name": "duplicates", "status": "PASS"}]

    result = compare_check_statuses(previous, current)

    missing = [
        item for item in result if item["change"] == "MISSING"
    ]

    assert len(missing) == 1
    assert missing[0]["check_name"] == "coordinates"


def test_duplicate_check_names_rejected():
    previous = [
        {"name": "duplicates", "status": "PASS"},
        {"name": "duplicates", "status": "FAIL"},
    ]
    current = [{"name": "duplicates", "status": "PASS"}]

    with pytest.raises(ValueError, match="Duplicate check name"):
        compare_check_statuses(previous, current)


# ============================================================
# PER-CHECK HISTORICAL ANALYTICS TESTS
# ============================================================

def test_check_history_status_counts(sample_history):
    result = analyze_check_history(sample_history)

    assert result["missing_values"]["total_runs"] == 3
    assert result["missing_values"]["pass_count"] == 2
    assert result["missing_values"]["warn_count"] == 0
    assert result["missing_values"]["fail_count"] == 1


def test_check_history_success_rate(sample_history):
    result = analyze_check_history(sample_history)

    assert result["missing_values"]["success_rate"] == pytest.approx(
        66.67, abs=0.01
    )
    assert result["duplicates"]["success_rate"] == pytest.approx(
        33.33, abs=0.01
    )
    assert result["coordinates"]["success_rate"] == 100.0


def test_check_history_multiple_reports(sample_history):
    result = analyze_check_history(sample_history)

    assert result["duplicates"]["total_runs"] == 3
    assert result["duplicates"]["warn_count"] == 2
    assert result["duplicates"]["pass_count"] == 1


def test_check_history_missing_check():
    history = [
        {
            "report": {
                "checks": [
                    {"name": "duplicates", "status": "PASS"}
                ]
            }
        },
        {
            "report": {
                "checks": [
                    {"name": "coordinates", "status": "PASS"}
                ]
            }
        },
    ]

    result = analyze_check_history(history)

    assert result["duplicates"]["total_runs"] == 1
    assert result["coordinates"]["total_runs"] == 1


def test_check_history_duplicate_names_rejected():
    history = [
        {
            "report": {
                "checks": [
                    {"name": "duplicates", "status": "PASS"},
                    {"name": "duplicates", "status": "FAIL"},
                ]
            }
        }
    ]

    with pytest.raises(ValueError, match="Duplicate check name"):
        analyze_check_history(history)


def test_check_history_invalid_status_rejected():
    history = [
        {
            "report": {
                "checks": [
                    {"name": "duplicates", "status": "UNKNOWN"}
                ]
            }
        }
    ]

    with pytest.raises(ValueError, match="Unknown check status"):
        analyze_check_history(history)


def test_check_history_empty():
    result = analyze_check_history([])

    assert result == {}


def test_check_comparison_uses_chronological_order(sample_history):
    # Intentionally provide reports in an unsorted order.
    unsorted_history = [
        sample_history[2],
        sample_history[0],
        sample_history[1],
    ]

    result = analyze_quality_trends(unsorted_history)
    snapshots = result["snapshots"]

    assert snapshots[0]["timestamp"] == "2026-12-10T10:00:00+00:00"
    assert snapshots[1]["timestamp"] == "2026-12-11T10:00:00+00:00"
    assert snapshots[2]["timestamp"] == "2026-12-12T10:00:00+00:00"

    day_11_changes = snapshots[1]["check_changes"]
    day_12_changes = snapshots[2]["check_changes"]

    missing_values_day_11 = next(
        item for item in day_11_changes
        if item["check_name"] == "missing_values"
    )

    missing_values_day_12 = next(
        item for item in day_12_changes
        if item["check_name"] == "missing_values"
    )

    assert missing_values_day_11["change"] == "UNCHANGED"
    assert missing_values_day_12["change"] == "REGRESSED"


# ============================================================
# RECURRING DATA QUALITY FAILURE TESTS
# ============================================================

def test_recurring_failure_detected():
    history = [
        {
            "archived_at_utc": "2026-12-16T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "missing_values", "status": "FAIL"}
                ]
            },
        },
        {
            "archived_at_utc": "2026-12-17T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "missing_values", "status": "FAIL"}
                ]
            },
        },
    ]

    result = analyze_quality_trends(history)
    check = result["check_analytics"]["missing_values"]

    assert check["fail_count"] == 2
    assert check["failure_rate"] == 100.0
    assert check["classification"] == "RECURRING_FAILURE"
    assert len(result["recurring_failures"]) == 1


def test_at_risk_check_classification():
    history = [
        {
            "archived_at_utc": "2026-12-15T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "missing_values", "status": "FAIL"}
                ]
            },
        },
        {
            "archived_at_utc": "2026-12-16T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "missing_values", "status": "PASS"}
                ]
            },
        },
        {
            "archived_at_utc": "2026-12-17T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "missing_values", "status": "PASS"}
                ]
            },
        },
    ]

    result = analyze_quality_trends(history)
    check = result["check_analytics"]["missing_values"]

    assert check["failure_rate"] == 33.33
    assert check["classification"] == "AT_RISK"


def test_healthy_check_classification():
    history = [
        {
            "archived_at_utc": "2026-12-16T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "duplicates", "status": "PASS"}
                ]
            },
        },
        {
            "archived_at_utc": "2026-12-17T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "duplicates", "status": "PASS"}
                ]
            },
        },
    ]

    result = analyze_quality_trends(history)

    assert (
        result["check_analytics"]["duplicates"]["classification"]
        == "HEALTHY"
    )


def test_recurring_failures_sorted_by_failure_rate():
    history = [
        {
            "archived_at_utc": "2026-12-16T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "check_a", "status": "FAIL"},
                    {"name": "check_b", "status": "FAIL"},
                ]
            },
        },
        {
            "archived_at_utc": "2026-12-17T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "check_a", "status": "FAIL"},
                    {"name": "check_b", "status": "FAIL"},
                ]
            },
        },
        {
            "archived_at_utc": "2026-12-18T10:00:00+00:00",
            "report": {
                "checks": [
                    {"name": "check_b", "status": "PASS"}
                ]
            },
        },
    ]

    result = analyze_quality_trends(history)
    failures = result["recurring_failures"]

    assert [item["check_name"] for item in failures] == [
        "check_a",
        "check_b",
    ]

    assert failures[0]["failure_rate"] == 100.0
    assert failures[1]["failure_rate"] == pytest.approx(
        66.67, abs=0.01
    )


def test_empty_history_has_no_recurring_failures():
    result = analyze_quality_trends([])

    assert result["check_analytics"] == {}
    assert result["recurring_failures"] == []


# ============================================================
# CSV EXPORT TESTS
# ============================================================

def test_export_snapshot_trends_csv(tmp_path, sample_history):
    trend_data = analyze_quality_trends(sample_history)
    output_file = tmp_path / "exports" / "snapshot_trends.csv"

    result = export_snapshot_trends_csv(trend_data, output_file)

    assert result.exists()

    with result.open("r", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert len(rows) == 3
    assert "timestamp" in rows[0]
    assert "quality_score" in rows[0]
    assert "overall_status" in rows[0]


def test_export_check_analytics_csv(tmp_path, sample_history):
    trend_data = analyze_quality_trends(sample_history)
    output_file = tmp_path / "exports" / "check_analytics.csv"

    result = export_check_analytics_csv(trend_data, output_file)

    assert result.exists()

    with result.open("r", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert len(rows) == 3

    missing_values = next(
        row for row in rows
        if row["check_name"] == "missing_values"
    )

    assert missing_values["total_runs"] == "3"
    assert missing_values["fail_count"] == "1"


def test_export_empty_snapshot_history(tmp_path):
    output_file = tmp_path / "empty_snapshots.csv"

    result = export_snapshot_trends_csv(
        {"snapshots": []},
        output_file,
    )

    assert result.exists()

    with result.open("r", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert rows == []


def test_export_empty_check_analytics(tmp_path):
    output_file = tmp_path / "empty_checks.csv"

    result = export_check_analytics_csv(
        {"check_analytics": {}},
        output_file,
    )

    assert result.exists()

    with result.open("r", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert rows == []


def test_export_recurring_failures_csv(tmp_path):
    trend_data = {
        "recurring_failures": [
            {
                "check_name": "missing_values",
                "total_runs": 3,
                "fail_count": 3,
                "failure_rate": 100.0,
                "classification": "RECURRING_FAILURE",
            }
        ]
    }

    output_file = tmp_path / "exports" / "recurring_failures.csv"

    result = export_recurring_failures_csv(trend_data, output_file)

    assert result.exists()

    with result.open("r", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert len(rows) == 1
    assert rows[0]["check_name"] == "missing_values"
    assert rows[0]["total_runs"] == "3"
    assert rows[0]["fail_count"] == "3"
    assert rows[0]["failure_rate"] == "100.0"
    assert rows[0]["classification"] == "RECURRING_FAILURE"


def test_export_empty_recurring_failures(tmp_path):
    output_file = tmp_path / "empty_failures.csv"

    result = export_recurring_failures_csv(
        {"recurring_failures": []},
        output_file
    )

    assert result.exists()

    with result.open("r", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert rows == []


def test_export_quality_summary_csv(tmp_path):
    summary = {
        "total_snapshots": 3,
        "status_distribution": {
            "PASS": 1,
            "WARN": 1,
            "FAIL": 1,
        },
        "regression_count": 2,
        "max_regression_streak": 2,
        "best_quality_score": 100.0,
        "best_quality_timestamp": "2026-12-10T10:00:00+00:00",
        "worst_quality_score": 50.0,
        "worst_quality_timestamp": "2026-12-12T10:00:00+00:00",
        "most_failing_check": {
            "check_name": "missing_values",
            "fail_count": 2,
        },
        "recurring_failure_count": 1,
    }

    output_file = tmp_path / "exports" / "quality_summary.csv"

    result = export_quality_summary_csv(summary, output_file)

    assert result.exists()

    with result.open("r", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert len(rows) == 1
    assert rows[0]["total_snapshots"] == "3"
    assert rows[0]["pass_count"] == "1"
    assert rows[0]["warn_count"] == "1"
    assert rows[0]["fail_count"] == "1"
    assert rows[0]["regression_count"] == "2"
    assert rows[0]["most_failing_check"] == "missing_values"
    assert rows[0]["recurring_failure_count"] == "1"
