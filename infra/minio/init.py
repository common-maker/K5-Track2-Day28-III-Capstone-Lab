import os
import sys
import boto3

client = boto3.client("s3", endpoint_url="http://minio:9000", region_name="us-east-1",
                      aws_access_key_id="day28", aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"])
existing = {b["Name"] for b in client.list_buckets()["Buckets"]}
for name in ("lake", "artifacts", "langfuse"):
    if name not in existing and "--check" not in sys.argv:
        client.create_bucket(Bucket=name)
    client.head_bucket(Bucket=name)
    print(name, "OK")
