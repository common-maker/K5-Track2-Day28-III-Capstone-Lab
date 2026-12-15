FROM python:3.12-slim

WORKDIR /app

COPY services/sandbox_runner/requirements.txt /app/services/sandbox_runner/requirements.txt
RUN pip install --no-cache-dir -r /app/services/sandbox_runner/requirements.txt

COPY services/__init__.py /app/services/__init__.py
COPY services/common/ /app/services/common/
COPY services/sandbox_runner/ /app/services/sandbox_runner/

EXPOSE 8090
CMD ["uvicorn", "services.sandbox_runner.app:app", "--host", "0.0.0.0", "--port", "8090"]
