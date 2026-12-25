#!/bin/sh
set -e

airflow db migrate
airflow connections import /opt/airflow/connections.json
rm -f /opt/airflow/passwords.json
cp /opt/airflow/passwords.source.json /opt/airflow/passwords.json
chmod 600 /opt/airflow/passwords.json

airflow dag-processor &
airflow scheduler &
exec airflow api-server --port 8080 --host 0.0.0.0
