from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


TargetSystem = Literal["drive_belt_system", "starter_motor", "timing_chain", "ignition_idle", "alternator"]
TARGET_LABELS = {
    "drive_belt_system": "겉벨트·텐셔너",
    "starter_motor": "스타터 모터",
    "timing_chain": "타이밍 체인·텐셔너",
    "ignition_idle": "점화 계통·불규칙 공회전",
    "alternator": "발전기 풀리·베어링",
}
TARGET_STATES = {
    "drive_belt_system": {"IDLE"},
    "starter_motor": {"STARTUP"},
    "timing_chain": {"IDLE", "STARTUP"},
    "ignition_idle": {"IDLE"},
    "alternator": {"IDLE"},
}
ASSESSMENT_LABELS = {
    "NORMAL_SUSPECTED": "정상 의심",
    "ABNORMAL_SUSPECTED": "이상 의심",
    "INSUFFICIENT_DATA": "판단 불가",
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UploadRequest(StrictModel):
    filename: str = Field(min_length=1, max_length=200)
    contentType: Literal["audio/wav", "audio/x-wav", "audio/mp4", "audio/m4a", "audio/mpeg", "audio/webm", "audio/ogg", "audio/flac", "video/mp4"]


class SampleContext(StrictModel):
    vehicleModel: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=100)
    operatingState: Literal["IDLE", "STARTUP"] | None = None
    engineWarm: bool | None = None
    rpm: int | None = Field(default=None, ge=0, le=20000)
    electricalLoad: bool | None = None


class RecordingContext(SampleContext):
    location: str = Field(default="엔진룸 주변", max_length=100)
    operatingState: Literal["IDLE", "STARTUP"] | None = "IDLE"
    targetSystem: TargetSystem | None = None
    # Personalization inputs. Not used for history matching.
    symptom: str | None = Field(default=None, max_length=300)
    driverLevel: Literal["beginner", "experienced"] = "beginner"
    # Start a new baseline with this recording, e.g. after a repair or a change of phone position.
    baselineReset: bool = False

    @model_validator(mode="after")
    def validate_target_state(self):
        if self.targetSystem and self.operatingState not in TARGET_STATES[self.targetSystem]:
            raise ValueError("Operating state does not match the selected target")
        return self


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
    # Personalized fields. trafficLight is always set by backend rules, never by a model.
    trafficLight: Literal["SHOP", "WATCH", "SAME", "BASELINE", "RERECORD"] | None = None
    driverExplanation: str | None = Field(default=None, max_length=1000)
    mechanicNote: str | None = Field(default=None, max_length=1000)
    nextActions: list[str] = Field(default_factory=list, max_length=5)


class TriageRequest(StrictModel):
    symptom: str = Field(min_length=2, max_length=300)
    vehicleModel: str | None = Field(default=None, max_length=100)
    mileageKm: int | None = Field(default=None, ge=0, le=2_000_000)
