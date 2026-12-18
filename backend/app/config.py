from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)
    data_dir: Path = Path("data")
    storage_mode: Literal["local", "s3"] = "local"
    report_mode: Literal["local", "bedrock", "nxtcloud", "claude"] = "local"
    assessment_mode: Literal["off", "mock", "nxtcloud"] = "off"
    assessment_reference_file: Path | None = None
    assessment_reference_dir: Path | None = None
    database_mode: Literal["sqlite", "dynamodb"] = "sqlite"
    dynamodb_table: str = "auto-doctor-analyses"
    dynamodb_uploads_table: str = "auto-doctor-uploads"
    history_candidates: int = Field(50, ge=1, le=100)
    history_references: int = Field(3, ge=1, le=5)
    aws_region: str = "ap-northeast-2"
    s3_bucket: str = ""
    bedrock_model_id: str = ""
    llm_api_key: SecretStr = SecretStr("")
    anthropic_api_key: SecretStr = SecretStr("")
    claude_model: str = "claude-opus-5-5"
    api_key: str = ""
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:5173"]
    max_upload_bytes: int = Field(20 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    max_duration_seconds: int = Field(60, ge=1, le=300)
    sample_rate: int = Field(16000, ge=8000, le=48000)

    @model_validator(mode="after")
    def validate_cloud(self):
        if self.assessment_mode != "off" and not (self.assessment_reference_file or self.assessment_reference_dir):
            raise ValueError("ASSESSMENT_REFERENCE_DIR or ASSESSMENT_REFERENCE_FILE is required for assessment")
        if self.storage_mode == "s3" and not self.s3_bucket:
            raise ValueError("S3_BUCKET is required")
        if self.report_mode == "bedrock" and not self.bedrock_model_id:
            raise ValueError("BEDROCK_MODEL_ID is required")
        if "nxtcloud" in (self.report_mode, self.assessment_mode) and not self.llm_api_key.get_secret_value().strip():
            raise ValueError("LLM_API_KEY is required for Nextcloud model calls")
        if self.report_mode == "claude" and not self.anthropic_api_key.get_secret_value().strip():
            raise ValueError("ANTHROPIC_API_KEY is required for REPORT_MODE=claude")
        if self.database_mode == "dynamodb" and self.storage_mode != "s3":
            raise ValueError("DynamoDB mode requires S3 for detailed reports")
        authenticated = (self.storage_mode == "s3" or self.report_mode != "local"
                         or self.assessment_mode == "nxtcloud" or self.database_mode == "dynamodb")
        if authenticated and not self.api_key:
            raise ValueError("API_KEY is required for cloud mode")
        return self
