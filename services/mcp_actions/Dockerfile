FROM python:3.12-slim

WORKDIR /app

COPY services/mcp_actions/requirements.txt /app/services/mcp_actions/requirements.txt
RUN pip install --no-cache-dir -r /app/services/mcp_actions/requirements.txt

COPY services/__init__.py /app/services/__init__.py
COPY services/common/ /app/services/common/
COPY services/mcp_actions/ /app/services/mcp_actions/

EXPOSE 8000
CMD ["uvicorn", "services.mcp_actions.app:app", "--host", "0.0.0.0", "--port", "8000"]
