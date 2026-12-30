import asyncio
import logging
import boto3

from functools import lru_cache
from pathlib import Path

from telegram_bot.core.config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()


@lru_cache
def get_s3_client():
    return boto3.client(
        "s3",
        region_name=settings.aws_region
    )

async def upload_document(
    *,
     local_path: str,
    s3_key: str,
    content_type: str | None = None,
):
    client = get_s3_client()

    extra_args = {}

    if content_type:
        extra_args["ContentType"] = content_type

    
    await asyncio.to_thread(
        client.upload_file,
        local_path,
        settings.s3_document_bucket,
        s3_key,
        ExtraArgs=extra_args or None,
    )

    return {
        "bucket": settings.s3_document_bucket,
        "key": s3_key,
    }



async def download_document(
    *,
    s3_key: str,
    destination: str,
):

    client = get_s3_client()

    Path(destination).parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    await asyncio.to_thread(
        client.download_file,
        settings.s3_document_bucket,
        s3_key,
        destination,
    )

    return destination


async def delete_document(
    *,
    s3_key: str,
):

    client = get_s3_client()

    await asyncio.to_thread(
        client.delete_object,
        Bucket=settings.s3_document_bucket,
        Key=s3_key,
    )


'''
for prod, do the below,
add encryption configuration to the bucket itself using SSE-KMS or SSE-S3, block public access, and 
configure lifecycle policies if you want to retain or expire old objects.
'''