
import re
import json
from pathlib import Path

import pandas as pd
from pandas.errors import EmptyDataError


REQUIRED_COLUMNS = [
    "DeviceID",
    "Latitude",
    "Longitude",
    "Timestamp"
]

SNOWFLAKE_COLUMN_MAPPING = {
    "DeviceID": "DEVICE_ID",
    "Latitude": "LATITUDE",
    "Longitude": "LONGITUDE",
    "Timestamp": "TS"
}

DEVICE_ID_PATTERN = re.compile(r"^DEV_[0-9A-F]{16}$")


def read_gps_batches(file_path, batch_size=100_000):
    """
    Read GPS records incrementally and preserve malformed
    coordinate values for validation instead of failing
    during CSV parsing.
    """

    file_path = Path(file_path)

    if not file_path.exists():
        raise FileNotFoundError(
            f"CSV file not found: {file_path}"
        )

    if not isinstance(batch_size, int) or isinstance(batch_size, bool):
        raise TypeError("Batch size must be an integer")

    if batch_size <= 0:
        raise ValueError(
            "Batch size must be greater than zero"
        )

    try:
        reader = pd.read_csv(
            file_path,
            chunksize=batch_size,
            dtype={
                "DeviceID": "string",
                "Latitude": "string",
                "Longitude": "string",
                "Timestamp": "string"
            },
            keep_default_na=True
        )

        for batch in reader:
            yield batch

    except EmptyDataError as error:
        raise ValueError(
            f"GPS CSV file is empty: {file_path}"
        ) from error


def validate_gps_batch(batch):
    """
    Validate the structure and values of one GPS batch.
    """

    # 1. Check required columns
    missing_columns = set(REQUIRED_COLUMNS) - set(batch.columns)

    if missing_columns:
        raise ValueError(
            f"Missing required columns: {sorted(missing_columns)}"
        )

    # 2. Check missing values
    if batch[REQUIRED_COLUMNS].isnull().any().any():
        raise ValueError("GPS batch contains missing values")

    # 3. Validate DeviceID format
    valid_ids = batch["DeviceID"].astype("string").str.match(
        DEVICE_ID_PATTERN
    )

    if not valid_ids.all():
        raise ValueError("Invalid DeviceID format")

    # 4. Validate numeric coordinates
    latitude = pd.to_numeric(
        batch["Latitude"], errors="coerce"
    )
    longitude = pd.to_numeric(
        batch["Longitude"], errors="coerce"
    )

    invalid_latitude = latitude.isna()
    invalid_longitude = longitude.isna()

    if invalid_latitude.any():
        raise ValueError(
            f"Found {invalid_latitude.sum()} non-numeric latitude values"
        )

    if invalid_longitude.any():
        raise ValueError(
            f"Found {invalid_longitude.sum()} non-numeric longitude values"
        )

    # 5. Validate coordinate ranges
    invalid_latitude_range = ~latitude.between(-90, 90)
    invalid_longitude_range = ~longitude.between(-180, 180)

    if invalid_latitude_range.any():
        raise ValueError(
            f"Invalid latitude: {invalid_latitude_range.sum()} out-of-range values"
        )

    if invalid_longitude_range.any():
        raise ValueError(
            f"Invalid longitude: {invalid_longitude_range.sum()} out-of-range values"
        )

    # 6. Validate timestamp parsing
    timestamps = batch["Timestamp"].astype("string")

    parsed_timestamps = pd.to_datetime(
        timestamps,
        errors="coerce",
        utc=True
    )

    if parsed_timestamps.isnull().any():
        raise ValueError("Invalid timestamp values")

    # 7. Check explicit timezone offset
    has_timezone = timestamps.str.contains(
        r"(?:Z|[+-]\d{2}:\d{2})$",
        regex=True
    )

    if not has_timezone.all():
        raise ValueError(
            "Timestamps must include a timezone offset"
        )

    return True


def prepare_gps_batch(batch):
    """
    Validate and prepare a batch for Snowflake.
    """

    validate_gps_batch(batch)

    prepared = batch.rename(
        columns=SNOWFLAKE_COLUMN_MAPPING
    ).copy()

    prepared["LATITUDE"] = pd.to_numeric(
        prepared["LATITUDE"]
    )

    prepared["LONGITUDE"] = pd.to_numeric(
        prepared["LONGITUDE"]
    )


    return prepared


def generate_ingestion_diagnostics(
    file_path,
    batch_size=100_000,
    output_path=None
):
    """
    Generate a detailed JSON diagnostics report
    for GPS data ingestion and quality monitoring.
    """

    total_records = 0
    total_batches = 0
    valid_batches = 0
    invalid_batches = 0

    valid_records = 0
    invalid_records = 0

    failure_reasons = {}
    record_failure_counts = {}
    unique_devices = set()

    min_latitude = float("inf")
    max_latitude = float("-inf")
    min_longitude = float("inf")
    max_longitude = float("-inf")

    earliest_timestamp = None
    latest_timestamp = None

    # Process each batch independently
    for batch in read_gps_batches(file_path, batch_size):

        total_batches += 1
        total_records += len(batch)

        try:
            validate_gps_batch(batch)

        except ValueError as error:
            invalid_batches += 1
            invalid_records += len(batch)

            reason = str(error)

            failure_reasons[reason] = (
                failure_reasons.get(reason, 0) + 1
            )

            record_failure_counts[reason] = (
                record_failure_counts.get(reason, 0)
                + len(batch)
            )

            continue

        valid_batches += 1
        valid_records += len(batch)

        # Track unique devices
        unique_devices.update(
            batch["DeviceID"].astype(str).unique()
        )

        # Calculate geographic boundaries
        latitude = pd.to_numeric(batch["Latitude"])
        longitude = pd.to_numeric(batch["Longitude"])

        min_latitude = min(min_latitude, latitude.min())
        max_latitude = max(max_latitude, latitude.max())

        min_longitude = min(min_longitude, longitude.min())
        max_longitude = max(max_longitude, longitude.max())

        # Calculate timestamp coverage
        timestamps = pd.to_datetime(
            batch["Timestamp"],
            utc=True
        )

        batch_start = timestamps.min()
        batch_end = timestamps.max()

        if earliest_timestamp is None or batch_start < earliest_timestamp:
            earliest_timestamp = batch_start

        if latest_timestamp is None or batch_end > latest_timestamp:
            latest_timestamp = batch_end

    # Calculate overall data quality
    has_valid_data = valid_batches > 0

    data_quality_percentage = (
        round((valid_records / total_records) * 100, 2)
        if total_records > 0 else 0
    )

    if total_records == 0:
        quality_status = "NO_DATA"
    elif data_quality_percentage == 100:
        quality_status = "EXCELLENT"
    elif data_quality_percentage >= 80:
        quality_status = "NEEDS_REVIEW"
    else:
        quality_status = "POOR"

    # Construct diagnostics report
    diagnostics = {
        "source_file": str(file_path),
        "batch_size": batch_size,

        "total_records_processed": total_records,
        "total_batches_processed": total_batches,

        "valid_batches": valid_batches,
        "invalid_batches": invalid_batches,

        "valid_records": valid_records,
        "invalid_records": invalid_records,

        "data_quality_percentage": data_quality_percentage,
        "quality_status": quality_status,

        "unique_devices": len(unique_devices),

        "geographic_bounds": {
            "min_latitude": min_latitude if has_valid_data else None,
            "max_latitude": max_latitude if has_valid_data else None,
            "min_longitude": min_longitude if has_valid_data else None,
            "max_longitude": max_longitude if has_valid_data else None
        },

        "timestamp_coverage": {
            "start": str(earliest_timestamp) if has_valid_data else None,
            "end": str(latest_timestamp) if has_valid_data else None
        },

        "validation_failures": failure_reasons,
        "record_failure_counts": record_failure_counts,

        "status": (
            "NO_DATA" if total_records == 0
            else "SUCCESS" if invalid_batches == 0
            else "COMPLETED_WITH_ERRORS"
        )
    }

    # Save diagnostics report when an output path is provided
    if output_path is not None:

        output_file = Path(output_path)
        output_file.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with open(
            output_file,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                diagnostics,
                file,
                indent=4
            )

    return diagnostics
