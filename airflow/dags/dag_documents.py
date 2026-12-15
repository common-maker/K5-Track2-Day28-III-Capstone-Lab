from datetime import datetime, timedelta, timezone
from airflow import DAG
from airflow.operators.python import PythonOperator
from day28_http import call_step

with DAG("documents", schedule="*/10 * * * *", start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
         max_active_runs=1, catchup=False, default_args={"retries": 2, "retry_delay": timedelta(seconds=20)}) as dag:
    previous = None
    for step in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"):
        current = PythonOperator(task_id=step, python_callable=call_step, op_kwargs={"step": step})
        if previous:
            previous >> current
        previous = current
