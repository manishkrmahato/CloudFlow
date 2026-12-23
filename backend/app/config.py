from functools import lru_cache
from uuid import UUID
from pydantic import Field, IPvAnyAddress
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_name: str = "CloudFlow"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://cloudflow:cloudflow@localhost:5432/cloudflow"
    jwt_secret: str = ""
    jwt_expire_minutes: int = 60
    login_attempts_per_minute: int = Field(default=30, ge=1)
    registration_attempts_per_minute: int = Field(default=8, ge=1)
    auth_trusted_proxy_ips: list[IPvAnyAddress] = Field(default_factory=list)
    aws_region: str = "ap-south-1"
    aws_profile: str | None = None
    aws_s3_bucket: str = ""
    aws_sqs_queue_url: str = ""
    aws_sqs_visibility_timeout: int = 180
    aws_endpoint_url: str | None = None
    s3_public_endpoint: str | None = None
    worker_poll_seconds: int = Field(default=10, ge=1, le=20)
    worker_recovery_seconds: int = Field(default=15, ge=1)
    max_image_pixels: int = Field(default=40_000_000, gt=0)
    admin_user_ids: list[UUID] = Field(default_factory=list)
    user_pending_jobs: int = Field(default=16, ge=5)
    user_jobs_per_minute: int = Field(default=24, ge=5)
    user_jobs_per_day: int = Field(default=120, ge=5)
    cors_origins: str = "http://localhost:8080,http://localhost:5173"
    max_upload_bytes: int = 10 * 1024 * 1024
    presigned_url_seconds: int = 300
    log_level: str = "INFO"
    @model_validator(mode="after")
    def validate_security(self):
        if self.environment == "production" and (
            len(self.jwt_secret.encode()) < 32 or self.jwt_secret == "replace-with-a-long-random-value"
        ):
            raise ValueError("JWT_SECRET must be at least 32 bytes and must not use the example value in production")
        return self
    @property
    def allowed_origins(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]
@lru_cache
def get_settings() -> Settings:
    return Settings()
settings = get_settings()
