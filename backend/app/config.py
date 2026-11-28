from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    data_dir: Path = Path("data")
    storage_mode: Literal["local", "s3"] = "local"
    report_mode: Literal["local", "bedrock"] = "local"
    database_mode: Literal["sqlite", "dynamodb"] = "sqlite"
    dynamodb_table: str = "auto-doctor-analyses"
    dynamodb_uploads_table: str = "auto-doctor-uploads"
    history_candidates: int = Field(50, ge=1, le=100)
    history_references: int = Field(3, ge=1, le=5)
    aws_region: str = "ap-northeast-2"
    s3_bucket: str = ""
    bedrock_model_id: str = ""
    api_key: str = ""
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:5173"]
    max_upload_bytes: int = Field(20 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    max_duration_seconds: int = Field(60, ge=1, le=300)
    sample_rate: int = Field(16000, ge=8000, le=48000)

    @model_validator(mode="after")
    def validate_cloud(self):
        if self.storage_mode == "s3" and not self.s3_bucket:
            raise ValueError("S3_BUCKET is required")
        if self.report_mode == "bedrock" and not self.bedrock_model_id:
            raise ValueError("BEDROCK_MODEL_ID is required")
        if self.database_mode == "dynamodb" and self.storage_mode != "s3":
            raise ValueError("DynamoDB mode requires S3 for detailed reports")
        if (self.storage_mode == "s3" or self.report_mode == "bedrock" or self.database_mode == "dynamodb") and not self.api_key:
            raise ValueError("API_KEY is required for cloud mode")
        return self
