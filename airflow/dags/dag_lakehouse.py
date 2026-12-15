from datetime import datetime, timedelta, timezone
from airflow import DAG
from airflow.operators.python import PythonOperator, ShortCircuitOperator
from day28_http import call_step

with DAG("lakehouse", schedule="* * * * *", start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
         max_active_runs=1, catchup=False, default_args={"retries": 2, "retry_delay": timedelta(seconds=20)}) as dag:
    previous = ShortCircuitOperator(task_id="cdc_to_bronze", python_callable=call_step,
                                    op_kwargs={"step": "bronze"})
    for task, step in [("bronze_to_silver", "silver"), ("contract_check", "contract"),
                       ("silver_to_gold", "gold"), ("publish", "publish")]:
        current = PythonOperator(task_id=task, python_callable=call_step, op_kwargs={"step": step})
        previous >> current
        previous = current
