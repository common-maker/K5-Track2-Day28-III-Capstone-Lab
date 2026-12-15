import json
import os
from pathlib import Path
from uuid import uuid4

from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError


class Storage:
    def __init__(self, root, options):
        self.root = root.rstrip("/")
        self.options = options
        self.s3 = None
        if root.startswith("s3://"):
            import boto3
            self.bucket = root[5:].strip("/")
            self.s3 = boto3.client("s3", endpoint_url=options["AWS_ENDPOINT_URL"])

    def table(self, name, version=None):
        try:
            return DeltaTable(f"{self.root}/{name}", version=version, storage_options=self.options)
        except TableNotFoundError:
            if version is not None:
                raise
            return None

    def rows(self, name, version=None):
        table = self.table(name, version)
        return [] if table is None else table.to_pyarrow_table(engine="datafusion").to_pylist()

    def write(self, name, data, append=False):
        write_deltalake(f"{self.root}/{name}", data, mode="append" if append else "overwrite",
                        storage_options=self.options)
        return self.table(name).version()

    def put(self, key, value):
        body = json.dumps(value, ensure_ascii=False, default=str).encode()
        if self.s3:
            self.s3.put_object(Bucket=self.bucket, Key=key, Body=body)
        else:
            path = Path(self.root, key)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix("." + str(uuid4()))
            tmp.write_bytes(body)
            os.replace(tmp, path)

    def get(self, key):
        if self.s3:
            try:
                return json.loads(self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read())
            except self.s3.exceptions.NoSuchKey:
                return None
        path = Path(self.root, key)
        return json.loads(path.read_bytes()) if path.exists() else None

    def keys(self, prefix):
        if not self.s3:
            return sorted(p.relative_to(self.root).as_posix()
                          for p in Path(self.root, prefix).rglob("*.json"))
        pages = self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix)
        return [obj["Key"] for page in pages for obj in page.get("Contents", [])]
