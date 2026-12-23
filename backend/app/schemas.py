from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from .models import JobStatus


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RegistrationCredentials(Credentials):
    password: str = Field(min_length=8, max_length=128)


class UserOut(BaseModel):
    id: UUID
    email: str
    model_config = ConfigDict(from_attributes=True)


class CurrentUserOut(UserOut):
    is_admin: bool


class JobSummary(BaseModel):
    total: int
    queued: int
    processing: int
    completed: int
    failed: int


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class OperationSpec(BaseModel):
    name: str
    width: int | None = Field(default=None, ge=1, le=5000)
    height: int | None = Field(default=None, ge=1, le=5000)
    quality: int | None = Field(default=None, ge=10, le=95)


class ResultMetadata(BaseModel):
    bytes: int
    format: Literal["jpeg", "png", "webp"]
    width: int
    height: int
    quality: int | None = None


class JobOut(BaseModel):
    id: UUID
    filename: str
    operation: str
    status: JobStatus
    attempt_count: int
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    preset_label: str | None = None
    result_metadata: ResultMetadata | None = None
    cache_hit: bool = False
    model_config = ConfigDict(from_attributes=True)


class UploadOut(BaseModel):
    jobs: list[JobOut]
