from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UploadRequest(StrictModel):
    filename: str = Field(min_length=1, max_length=200)
    contentType: Literal["audio/wav", "audio/x-wav", "audio/mp4", "audio/m4a", "audio/mpeg", "audio/webm", "audio/ogg", "audio/flac"]


class RecordingContext(StrictModel):
    location: str = Field(default="엔진룸 주변", max_length=100)
    operatingState: Literal["IDLE"] = "IDLE"
    engineWarm: bool | None = None
    rpm: int | None = Field(default=None, ge=0, le=20000)


class AnalysisRequest(StrictModel):
    vehicleId: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    uploadId: UUID
    recordingContext: RecordingContext = Field(default_factory=RecordingContext)


class Report(StrictModel):
    status: Literal["INSUFFICIENT_DATA"] = "INSUFFICIENT_DATA"
    summary: str = Field(min_length=1, max_length=1000)
    observedFeatures: list[str] = Field(max_length=10)
    analysisLimitations: list[str] = Field(min_length=1, max_length=10)
    recommendedChecks: list[str] = Field(max_length=10)
