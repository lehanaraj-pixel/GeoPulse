# Week 3: Data Ingestion, PySpark Spatial Processing, and PostgreSQL Serving Layer

## Overview
In Week 3, we built and executed the core data pipeline for **GeoPulse**, moving 1,000,000 raw GPS pings from cloud storage in Google BigQuery through a distributed spatial-linking ETL job in PySpark/Apache Sedona, and loading the refined analytical tables into a Supabase-hosted PostgreSQL database ready for backend consumption.

---

## 1. Raw Data Upload to BigQuery
* **Dataset:** 1,000,000 raw GPS ping records (`DeviceID`, `Latitude`, `Longitude`, `Timestamp`) for Bengaluru.
* **Storage Setup:** Uploaded and stored the raw dataset as a native BigQuery table (`bengaluru_test_1m`) within the BigQuery Sandbox environment.
* **Access & Security:** Configured a Google Cloud Service Account with `BigQuery Data Viewer` and `BigQuery Read Session User` roles, and securely mounted the JSON credentials and `.env` configuration in Google Drive for our VS Code + Google Colab runtime.



---




## 2. PySpark & Apache Sedona Spatial Processing
* **Data Extraction:** Resolved Spark 4.0 BigQuery connector compatibility issues by pulling the 1,000,000 rows from BigQuery via the Python BigQuery client and Apache Arrow into a local Parquet file (`/tmp/raw_gps.parquet`), then loading it directly into PySpark.
* **Data Cleaning:** Cast fields to strict types, filtered out null or out-of-bounds coordinates, deduplicated pings on `(device_id, ts, lat, lon)`, and constructed Sedona spatial points (`ST_Point`).
* **Spatial Linking:** Joined GPS pings against the store catalog (`BLR_001`, `BLR_002`, `BLR_003`) using a fast bounding-box pre-filter followed by exact spherical distance calculation (`ST_DistanceSphere`) within a 500m catchment radius.
* **Behavioral Aggregations:**
  * Computed device-level activity centroids (`avg_lat`, `avg_lon`, `total_pings`, `active_days`).
  * Aggregated catchment presence per `(store_id, device_id)` including ping counts, minimum distance, and first/last seen timestamps.
  * Grouped pings within a 20m store radius into 1-hour visit sessions (requiring at least 3 pings) to calculate confirmed visits and dwell time.
  * Flagged suspected staff devices based on session dwell times ($\ge 240$ minutes).




---





## 3. Uploading Processed Data to PostgreSQL (Supabase)
* **Database Setup:** Provisioned a PostgreSQL instance on Supabase and configured connection via the IPv4-compatible **Session Pooler** (Port `5432`) with SSL enabled.
* **JDBC Export:** Used the PostgreSQL JDBC driver (`org.postgresql:postgresql:42.7.15`) in PySpark with batched writes (`batchsize=5000`, `numPartitions=4`) to write three refined, query-ready tables into the `public` schema:
  1. `public.stores_dim` — Store metadata, coordinates, and attractiveness scores.
  2. `public.device_centroids` — Aggregated device locations and activity counts for Huff Gravity modeling.
  3. `public.store_device_links` — Linked store-device catchment metrics, confirmed visits, dwell times, and staff flags.

---





## 4. Backend Readiness
* Indexed `store_device_links (store_id, device_id)` and `device_centroids (device_id)` in PostgreSQL for fast API lookups.
* Structured the serving layer so the Node.js/Express backend can query Supabase directly to dynamically compare any pair of stores on the map, compute overlap/erosion and Huff Gravity probabilities, and generate `summary.json`.