import json
from pathlib import Path
import os
import snowflake.connector
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
def get_snowflake_connection():
    return snowflake.connector.connect(
        account=os.getenv("SNOWFLAKE_ACCOUNT"),
        user=os.getenv("SNOWFLAKE_USER"),
        password=os.getenv("SNOWFLAKE_PASSWORD"),
        warehouse=os.getenv("SNOWFLAKE_WAREHOUSE"),
        database=os.getenv("SNOWFLAKE_DATABASE"),
        schema=os.getenv("SNOWFLAKE_SCHEMA"),
    )

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="GeoPulse Analytics API",
    description="API for serving processed GeoPulse mobility analytics.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
   allow_origins=[
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://geopulse-analytics.netlify.app",
],
    allow_credentials=True,
    allow_methods=["GET"],
    allow_headers=["*"],
)

DATA_FILE = (
    Path(__file__).resolve().parents[1]
    / "dashboard"
    / "public"
    / "data"
    / "summary.json"
)


def read_summary():
    if not DATA_FILE.is_file():
        raise HTTPException(status_code=404, detail="GeoPulse summary JSON was not found.")

    try:
        with DATA_FILE.open("r", encoding="utf-8") as file:
            return json.load(file)
    except json.JSONDecodeError as error:
        raise HTTPException(status_code=500, detail="GeoPulse summary JSON is invalid.") from error


@app.get("/api/health")
def health_check():
    return {"status": "ok", "data_file_available": DATA_FILE.is_file()}


@app.get("/api/summary")
def get_summary():
    return read_summary()


@app.get("/api/metadata")
def get_metadata():
    return read_summary()["metadata"]


@app.get("/api/stores")
def get_stores():
    return read_summary()["stores"]


@app.get("/api/overlap")
def get_overlap():
    return read_summary()["overlap"]


@app.get("/api/density")
def get_density():
    return read_summary()["density_grid"]


@app.get("/api/hourly")
def get_hourly():
    return read_summary()["hourly"]


@app.get("/api/daily")
def get_daily():
    return read_summary()["daily"]


@app.get("/api/disclaimer")
def get_disclaimer():
    return {"disclaimer": read_summary()["disclaimer"]}
@app.get("/api/snowflake/health")
def snowflake_health():
    connection = None
    try:
        connection = get_snowflake_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT CURRENT_DATABASE(), CURRENT_SCHEMA(), CURRENT_WAREHOUSE()")
        result = cursor.fetchone()
        cursor.close()

        return {
            "status": "connected",
            "database": result[0],
            "schema": result[1],
            "warehouse": result[2],
        }
    except Exception as error:
        raise HTTPException(
            status_code=503,
            detail=f"Snowflake connection failed: {str(error)}",
        )
    finally:
        if connection:
            connection.close()

@app.get("/api/snowflake/density")
def get_snowflake_density():
    connection = None
    try:
        connection = get_snowflake_connection()
        cursor = connection.cursor()

        cursor.execute("""
            SELECT CELL_ID, LATITUDE, LONGITUDE, PINGS,
                   ST_ASWKT(LOCATION) AS LOCATION
            FROM GPS_DENSITY
            ORDER BY PINGS DESC
        """)

        columns = [column[0].lower() for column in cursor.description]
        records = [
            dict(zip(columns, row))
            for row in cursor.fetchall()
        ]

        cursor.close()

        return {
            "source": "Snowflake",
            "cell_count": len(records),
            "total_pings": sum(row["pings"] for row in records),
            "cells": records,
        }

    except Exception as error:
        raise HTTPException(
            status_code=503,
            detail=f"Could not retrieve Snowflake density data: {str(error)}",
        )

    finally:
        if connection:
            connection.close()
