FROM python:3.12-slim
RUN pip install --no-cache-dir boto3
COPY infra/minio/init.py /init.py
CMD ["python", "/init.py"]
