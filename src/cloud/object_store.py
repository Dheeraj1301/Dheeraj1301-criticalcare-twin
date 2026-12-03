"""S3-compatible immutable snapshot storage (MinIO in the free stack)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


class SnapshotObjectStore:
    def __init__(
        self,
        endpoint_url: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
        client: Any | None = None,
    ) -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.bucket = bucket
        self.client = client or boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}),
        )

    def ensure_bucket(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            if exc.response["Error"]["Code"] not in {"404", "NoSuchBucket", "NotFound"}:
                raise
            self.client.create_bucket(Bucket=self.bucket)

    def archive(self, patient_key: str, version: int, payload: dict[str, Any]) -> str:
        self.ensure_bucket()
        observed = payload.get("timestamp") or datetime.now(timezone.utc).isoformat()
        date = str(observed)[:10]
        key = f"twins/{patient_key}/{date}/v{version:08d}-{payload['message_id']}.json"
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body,
                                   ContentType="application/json", IfNoneMatch="*")
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
            with self.client.get_object(Bucket=self.bucket, Key=key)["Body"] as existing:
                if existing.read() != body:
                    raise ValueError("Archive key already contains a different snapshot") from exc
        return key

    def online(self) -> bool:
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return True
        except ClientError as exc:
            return exc.response["Error"]["Code"] in {"404", "NoSuchBucket", "NotFound"}
        except BotoCoreError:
            return False
