FROM python:3.12-slim

WORKDIR /app

COPY services/agent_api/requirements.txt /app/services/agent_api/requirements.txt
RUN pip install --no-cache-dir -r /app/services/agent_api/requirements.txt

COPY services/__init__.py /app/services/__init__.py
COPY services/common/ /app/services/common/
COPY services/agent_api/ /app/services/agent_api/

EXPOSE 8000
CMD ["uvicorn", "services.agent_api.app:app", "--host", "0.0.0.0", "--port", "8000"]
