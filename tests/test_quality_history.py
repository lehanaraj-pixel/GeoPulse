
import pytest

from quality_history import QualityHistory


@pytest.fixture
def history_manager(tmp_path):
    return QualityHistory(tmp_path / "quality_history.json")


@pytest.fixture
def sample_report():
    return {
        "dataset": {
            "total_records": 1000,
            "unique_devices": 100
        },
        "summary": {
            "overall_status": "PASS"
        },
        "checks": [
            {"name": "missing_values", "status": "PASS"},
            {"name": "duplicates", "status": "PASS"}
        ]
    }


def test_archive_report_generates_fingerprint(
    history_manager, sample_report
):
    entry = history_manager.archive_report(sample_report)

    assert len(entry["fingerprint"]) == 64
    assert entry["report"] == sample_report


def test_duplicate_report_is_rejected(
    history_manager, sample_report
):
    history_manager.archive_report(sample_report)

    with pytest.raises(ValueError, match="Duplicate"):
        history_manager.archive_report(sample_report)

    assert history_manager.get_report_count() == 1


def test_different_report_can_be_archived(
    history_manager, sample_report
):
    history_manager.archive_report(sample_report)

    updated_report = {
        **sample_report,
        "dataset": {
            "total_records": 2000,
            "unique_devices": 150
        }
    }

    history_manager.archive_report(updated_report)

    assert history_manager.get_report_count() == 2


def test_archive_statistics_for_empty_history(history_manager):
    statistics = history_manager.get_archive_statistics()

    assert statistics["total_reports"] == 0
    assert statistics["pass_count"] == 0
    assert statistics["warn_count"] == 0
    assert statistics["fail_count"] == 0


def test_archive_status_distribution(history_manager, sample_report):
    history_manager.archive_report(sample_report)

    warn_report = {
        **sample_report,
        "summary": {"overall_status": "WARN"}
    }

    fail_report = {
        **sample_report,
        "summary": {"overall_status": "FAIL"}
    }

    history_manager.archive_report(warn_report)
    history_manager.archive_report(fail_report)

    statistics = history_manager.get_archive_statistics()

    assert statistics["total_reports"] == 3
    assert statistics["pass_count"] == 1
    assert statistics["warn_count"] == 1
    assert statistics["fail_count"] == 1


def test_archive_statistics_track_unknown_status(
    history_manager, sample_report
):
    unknown_report = {
        **sample_report,
        "summary": {"overall_status": "UNKNOWN"}
    }

    history_manager.archive_report(unknown_report)

    statistics = history_manager.get_archive_statistics()

    assert statistics["unknown_count"] == 1


def test_archive_timestamps_are_recorded(
    history_manager, sample_report
):
    entry = history_manager.archive_report(sample_report)

    statistics = history_manager.get_archive_statistics()

    assert statistics["first_archived_at"] == entry["archived_at_utc"]
    assert statistics["latest_archived_at"] == entry["archived_at_utc"]


def test_clear_history_uses_archive_writer(
    history_manager, sample_report
):
    history_manager.archive_report(sample_report)

    assert history_manager.clear_history() is True
    assert history_manager.get_report_count() == 0
