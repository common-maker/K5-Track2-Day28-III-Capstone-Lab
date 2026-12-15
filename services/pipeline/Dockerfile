FROM python:3.12-slim
WORKDIR /app
COPY services/pipeline/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/__init__.py services/
COPY services/common services/common
COPY services/pipeline services/pipeline
COPY contracts contracts
CMD ["uvicorn","services.pipeline.app:app","--host","0.0.0.0","--port","8000","--no-access-log"]
