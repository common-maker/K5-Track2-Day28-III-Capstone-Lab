FROM python:3.12-slim

WORKDIR /app

COPY services/research_agent/requirements.txt /app/services/research_agent/requirements.txt
RUN pip install --no-cache-dir -r /app/services/research_agent/requirements.txt

COPY services/__init__.py /app/services/__init__.py
COPY services/common/ /app/services/common/
COPY services/research_agent/ /app/services/research_agent/

EXPOSE 8000
CMD ["uvicorn", "services.research_agent.app:app", "--host", "0.0.0.0", "--port", "8000"]
