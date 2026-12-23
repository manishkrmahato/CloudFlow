from threading import Lock

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from .config import settings


_clients = {}
_client_lock = Lock()


def _create_client(service: str, endpoint: str | None):
    kwargs = {
        "region_name": settings.aws_region,
        "config": Config(
            connect_timeout=5,
            read_timeout=30,
            retries={
                "max_attempts": 4,
                "mode": "standard",
            }
        ),
    }

    if endpoint:
        kwargs["endpoint_url"] = endpoint

    session = (
        boto3.Session(
            profile_name=settings.aws_profile,
            region_name=settings.aws_region,
        )
        if settings.aws_profile
        else boto3.Session(region_name=settings.aws_region)
    )

    return session.client(service, **kwargs)


def client(service: str, endpoint: str | None = None):
    endpoint = endpoint or settings.aws_endpoint_url
    key = service, endpoint
    with _client_lock:
        if key not in _clients:
            _clients[key] = _create_client(service, endpoint)
        return _clients[key]


def s3():
    return client("s3")


def download_s3():
    return client("s3", settings.s3_public_endpoint) if settings.s3_public_endpoint else s3()


def sqs():
    return client("sqs")


def s3_transfer_config():
    return TransferConfig(
        multipart_threshold=1024 * 1024,
        multipart_chunksize=1024 * 1024,
        use_threads=False,
    )
