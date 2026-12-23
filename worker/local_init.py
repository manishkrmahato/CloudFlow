from app.aws import s3, sqs
from app.config import settings


if __name__ == "__main__":
    if not settings.aws_endpoint_url or settings.environment != "local":
        raise RuntimeError("Local initialization requires ENVIRONMENT=local and AWS_ENDPOINT_URL")
    s3().create_bucket(Bucket=settings.aws_s3_bucket)
    sqs().create_queue(QueueName=settings.aws_sqs_queue_url.rsplit("/", 1)[-1])
