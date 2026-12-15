FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir "psycopg[binary]"

COPY data_gen/ /app/data_gen/

CMD ["python", "-m", "data_gen.seed_postgres"]
