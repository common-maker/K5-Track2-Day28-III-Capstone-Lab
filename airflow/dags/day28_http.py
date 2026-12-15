import os

import requests
from airflow.exceptions import AirflowFailException


def call_step(step, run_id, **_):
    response = requests.post("http://pipeline:8000/steps/" + step,
                             headers={"Authorization": "Bearer " + os.environ["PIPELINE_TOKEN"]},
                             json={"airflow_run_id": run_id}, timeout=180)
    if response.status_code == 422:
        raise AirflowFailException("Contract failure: " + str(response.json().get("failed")))
    response.raise_for_status()
    result = response.json()
    return result.get("needs_publish", result["changed"])
