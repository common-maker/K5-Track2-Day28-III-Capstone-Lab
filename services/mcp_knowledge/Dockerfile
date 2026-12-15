FROM python:3.12-slim

WORKDIR /app

COPY services/mcp_knowledge/requirements.txt /app/services/mcp_knowledge/requirements.txt
RUN pip install --no-cache-dir -r /app/services/mcp_knowledge/requirements.txt

COPY services/__init__.py /app/services/__init__.py
COPY services/common/ /app/services/common/
COPY services/mcp_knowledge/ /app/services/mcp_knowledge/

EXPOSE 8000
CMD ["uvicorn", "services.mcp_knowledge.app:app", "--host", "0.0.0.0", "--port", "8000"]
