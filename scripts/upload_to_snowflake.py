
import json
import os
from pathlib import Path

import snowflake.connector
from dotenv import load_dotenv

# Project paths
ROOT_DIR = Path(__file__).resolve().parents[1]
SUMMARY_FILE = ROOT_DIR / "dashboard" / "public" / "data" / "summary.json"

# Load credentials
load_dotenv(ROOT_DIR / ".env")


def upload_density_data():
    with open(SUMMARY_FILE, "r", encoding="utf-8") as file:
        summary = json.load(file)

    cells = summary["density_grid"]["cells"]

    connection = snowflake.connector.connect(
        account=os.getenv("SNOWFLAKE_ACCOUNT"),
        user=os.getenv("SNOWFLAKE_USER"),
        password=os.getenv("SNOWFLAKE_PASSWORD"),
        warehouse=os.getenv("SNOWFLAKE_WAREHOUSE"),
        database=os.getenv("SNOWFLAKE_DATABASE"),
        schema=os.getenv("SNOWFLAKE_SCHEMA"),
        enable_server_session_keep_alive_auto_detection=False,
    )

    try:
        cursor = connection.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS GPS_DENSITY (
                CELL_ID VARCHAR(100),
                LATITUDE FLOAT,
                LONGITUDE FLOAT,
                PINGS NUMBER,
                LOCATION GEOGRAPHY,
                CREATED_AT TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
            )
        """)

        cursor.execute("TRUNCATE TABLE GPS_DENSITY")

        rows = [
            (
                f"CELL_{index + 1}",
                float(cell["latitude"]),
                float(cell["longitude"]),
                int(cell["pings"]),
                f"POINT({cell['longitude']} {cell['latitude']})",
            )
            for index, cell in enumerate(cells)
        ]
        cursor.executemany("""
            INSERT INTO GPS_DENSITY
            (CELL_ID, LATITUDE, LONGITUDE, PINGS)
            VALUES (%s, %s, %s, %s)
        """, [
            (cell_id, lat, lon, pings)
            for cell_id, lat, lon, pings, _ in rows
        ])

        cursor.execute("""
            UPDATE GPS_DENSITY
            SET LOCATION = ST_MAKEPOINT(LONGITUDE, LATITUDE)
        """)

        cursor.execute("SELECT COUNT(*) FROM GPS_DENSITY")
        total = cursor.fetchone()[0]

        print(f"Successfully uploaded {total} GPS density cells.")

        cursor.close()
    finally:
        connection.close()


if __name__ == "__main__":
    upload_density_data()
