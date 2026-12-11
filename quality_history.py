
import json
from pathlib import Path
from datetime import datetime, timezone


class QualityHistory:
    """Manage historical GeoPulse data quality reports."""

    def __init__(self, history_path="data/quality_history.json"):
        self.history_path = Path(history_path)
        self.history_path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

    def load_history(self):
        """Load previously stored quality reports."""

        if not self.history_path.exists():
            return []

        try:
            with self.history_path.open(
                "r", encoding="utf-8"
            ) as file:
                history = json.load(file)

        except json.JSONDecodeError as error:
            raise ValueError(
                "Quality history file contains invalid JSON"
            ) from error

        if not isinstance(history, list):
            raise ValueError(
                "Quality history must contain a list"
            )

        return history

    def validate_report(self, report):
        """Validate the minimum required report structure."""

        if not isinstance(report, dict):
            raise TypeError("Report must be a dictionary")

        required_fields = {"dataset", "summary", "checks"}

        if not required_fields.issubset(report):
            raise ValueError(
                "Report is missing required fields"
            )

        if not isinstance(report["dataset"], dict):
            raise ValueError("'dataset' must be a dictionary")

        if not isinstance(report["summary"], dict):
            raise ValueError("'summary' must be a dictionary")

        if not isinstance(report["checks"], list):
            raise ValueError("'checks' must be a list")

        return True

    def archive_report(self, report):
        """Add a new report to historical storage."""

        self.validate_report(report)

        history = self.load_history()

        entry = {
            "archived_at_utc": datetime.now(
                timezone.utc
            ).isoformat(),
            "report": report
        }

        history.append(entry)

        with self.history_path.open(
            "w", encoding="utf-8"
        ) as file:
            json.dump(history, file, indent=4)

        return entry

    def get_latest_report(self):
        """Return the most recently archived report."""

        history = self.load_history()

        if not history:
            return None

        return history[-1]

    def get_report_count(self):
        """Return the total number of archived reports."""

        return len(self.load_history())

    def get_reports_by_date(self, start_date, end_date):
        """Retrieve reports within an inclusive date range."""

        history = self.load_history()

        start = datetime.fromisoformat(start_date)
        end = datetime.fromisoformat(end_date)

        if start > end:
            raise ValueError(
                "Start date cannot be after end date"
            )

        matching_reports = []

        for entry in history:
            archived_at = datetime.fromisoformat(
                entry["archived_at_utc"]
            )

            if start <= archived_at <= end:
                matching_reports.append(entry)

        return matching_reports

    def clear_history(self):
        """Remove all archived reports."""

        with self.history_path.open(
            "w", encoding="utf-8"
        ) as file:
            json.dump([], file, indent=4)

        return True
