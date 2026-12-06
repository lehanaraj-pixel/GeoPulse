import os

from sedona.spark import SedonaContext


def main():
    local_dir = os.environ.get(
        "GEOPULSE_SPARK_LOCAL_DIR",
        "C:/geopulse-tmp"
    )
    os.makedirs(local_dir, exist_ok=True)

    spark = (
        SedonaContext.builder()
        .master("local[2]")
        .appName("GeoPulse-Sedona-Test")
        .config("spark.local.dir", local_dir)
        .config(
            "spark.jars.packages",
            "org.apache.sedona:sedona-spark-shaded-4.1_2.13:1.9.1"
        )
        .getOrCreate()
    )

    try:
        sedona = SedonaContext.create(spark)

        sedona.sql(
            "SELECT ST_AsText(ST_Point(77.6, 12.9)) AS test_point"
        ).show(truncate=False)

        print("Spark version:", spark.version)
        print("GeoPulse Spark and Sedona test: SUCCESS")

    finally:
        spark.stop()


if __name__ == "__main__":
    main()
