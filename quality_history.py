
import hashlib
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

    def _generate_fingerprint(self, report):
        """Generate a stable hash for duplicate detection."""

        normalized_report = json.dumps(
            report,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False
        )

        return hashlib.sha256(
            normalized_report.encode("utf-8")
        ).hexdigest()

    def _save_history(self, history):
        """Save history atomically to reduce corruption risk."""

        temporary_path = self.history_path.with_suffix(
            self.history_path.suffix + ".tmp"
        )

        try:
            with temporary_path.open(
                "w", encoding="utf-8"
            ) as file:
                json.dump(history, file, indent=4)

            temporary_path.replace(self.history_path)

        finally:
            if temporary_path.exists():
                temporary_path.unlink()

    def archive_report(self, report):
        """Archive a report while preventing duplicates."""

        self.validate_report(report)

        fingerprint = self._generate_fingerprint(report)
        history = self.load_history()

        for entry in history:
            existing_fingerprint = self._generate_fingerprint(
                entry["report"]
            )

            if fingerprint == existing_fingerprint:
                raise ValueError(
                    "Duplicate quality report already archived"
                )

        entry = {
            "archived_at_utc": datetime.now(
                timezone.utc
            ).isoformat(),
            "report": report,
            "fingerprint": fingerprint
        }

        history.append(entry)
        self._save_history(history)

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

    def get_archive_statistics(self):
        """Summarize the distribution of archived report statuses."""

        history = self.load_history()

        statistics = {
            "total_reports": len(history),
            "pass_count": 0,
            "warn_count": 0,
            "fail_count": 0,
            "unknown_count": 0,
            "first_archived_at": None,
            "latest_archived_at": None
        }

        if not history:
            return statistics

        statistics["first_archived_at"] = (
            history[0]["archived_at_utc"]
        )

        statistics["latest_archived_at"] = (
            history[-1]["archived_at_utc"]
        )

        for entry in history:
            status = (
                entry.get("report", {})
                .get("summary", {})
                .get("overall_status", "UNKNOWN")
            )

            status = str(status).upper()

            if status == "PASS":
                statistics["pass_count"] += 1

            elif status == "WARN":
                statistics["warn_count"] += 1

            elif status == "FAIL":
                statistics["fail_count"] += 1

            else:
                statistics["unknown_count"] += 1

        return statistics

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

        self._save_history([])

        return True
