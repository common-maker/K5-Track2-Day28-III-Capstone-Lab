FROM python:3.12-slim
WORKDIR /app
COPY services/embed_server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/__init__.py services/
COPY services/common services/common
COPY services/embed_server services/embed_server
CMD ["uvicorn","services.embed_server.app:app","--host","0.0.0.0","--port","8080","--no-access-log"]
