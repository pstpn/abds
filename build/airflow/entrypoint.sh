#!/bin/sh
set -e

airflow db migrate
airflow connections import /opt/airflow/connections.json

airflow dag-processor &
airflow scheduler &
exec airflow api-server --port 8080 --host 0.0.0.0
