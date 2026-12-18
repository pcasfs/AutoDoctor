"""API Gateway HTTP API v2 entry point for audio uploads and analyses."""

import base64
import binascii
import json
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError

from app.analyses import AnalysisSubmissionError, confirm_baseline, submit_analysis
from app.dynamo import DynamoDatabase
from app.claude_ai import triage
from app.models import AnalysisRequest, TriageRequest, UploadRequest
from app.storage import Storage
from app.uploads import issue_upload

logger = logging.getLogger(__name__)
ANALYSIS_STATUS_ROUTE = "GET /analyses/{analysisId}"
BASELINE_ROUTE = "POST /analyses/{analysisId}/baseline"


@dataclass(frozen=True)
class CloudSettings:
    aws_region: str
    s3_bucket: str
    dynamodb_uploads_table: str
    dynamodb_table: str | None
    max_upload_bytes: int
    storage_mode: str = "s3"
    data_dir: Path = Path("/tmp/auto-doctor")


@lru_cache(maxsize=1)
def cloud_services():
    settings = CloudSettings(
        aws_region=os.environ["AWS_REGION"],
        s3_bucket=os.environ["S3_BUCKET"],
        dynamodb_uploads_table=os.environ.get("DYNAMODB_UPLOADS_TABLE", "auto-doctor-uploads"),
        dynamodb_table=os.environ.get("DYNAMODB_TABLE"),
        max_upload_bytes=int(os.environ.get("MAX_UPLOAD_BYTES", 20 * 1024 * 1024)),
    )
    if not 1024 <= settings.max_upload_bytes <= 100 * 1024 * 1024:
        raise ValueError("MAX_UPLOAD_BYTES is outside the supported range")
    storage = Storage(settings)
    return DynamoDatabase(settings, storage), storage, settings


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
        "body": json.dumps(body),
    }


def parse_body(event, request_model):
    raw = event.get("body")
    if raw is not None and event.get("isBase64Encoded"):
        raw = base64.b64decode(raw, validate=True)
    return request_model.model_validate_json(raw if raw is not None else "null")


def handler(event, _context):
    route = event.get("routeKey")
    request_model = {"POST /uploads": UploadRequest, "POST /analyses": AnalysisRequest,
                     "POST /triage": TriageRequest}.get(route)
    if event.get("version") != "2.0" or (request_model is None and route not in (ANALYSIS_STATUS_ROUTE, BASELINE_ROUTE)):
        return response(404, {"detail": "Not Found"})

    try:
        if route in (ANALYSIS_STATUS_ROUTE, BASELINE_ROUTE):
            raw_id = (event.get("pathParameters") or {}).get("analysisId")
            if not isinstance(raw_id, str):
                raise ValueError("Missing analysis ID")
            analysis_id = str(UUID(raw_id))
        else:
            request = parse_body(event, request_model)
    except binascii.Error:
        return response(422, {"detail": [{"loc": ["body"], "type": "json_invalid", "msg": "Invalid JSON body"}]})
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False, include_input=False)
        for error in errors:
            error["loc"] = ["body", *error["loc"]]
        return response(422, {"detail": errors})
    except ValueError:
        return response(422, {"detail": [{"loc": ["path", "analysisId"], "type": "uuid_parsing",
                                          "msg": "Input should be a valid UUID"}]})

    if route == "POST /triage":
        result, provider = triage(request.symptom, request.vehicleModel, request.mileageKm,
                                  api_key=os.environ.get("ANTHROPIC_API_KEY", "").strip(),
                                  model=os.environ.get("CLAUDE_MODEL"),
                                  gateway_key=os.environ.get("LLM_API_KEY", "").strip())
        return response(200, {**result, "provider": provider})

    try:
        db, storage, settings = cloud_services()
        if route == "POST /uploads":
            return response(201, issue_upload(db, storage, request, settings.max_upload_bytes))
        if not settings.dynamodb_table:
            logger.error("DYNAMODB_TABLE is required for analysis routes")
            return response(503, {"detail": "CLOUD_STORAGE_UNAVAILABLE"})
        if route == BASELINE_ROUTE:
            return response(200, confirm_baseline(db, analysis_id))
        if route == ANALYSIS_STATUS_ROUTE:
            analysis = db.analysis(analysis_id)
            if analysis is None:
                return response(404, {"detail": "ANALYSIS_NOT_FOUND"})
            return response(200, analysis)
        return response(202, submit_analysis(db, storage, request))
    except AnalysisSubmissionError as exc:
        return response(exc.status_code, {"detail": str(exc)})
    except ClientError as exc:
        error_code = exc.response.get("Error", {}).get("Code", "Unknown")
        logger.warning("Cloud request failed: route=%s operation=%s code=%s", route, exc.operation_name, error_code)
        return response(503, {"detail": "CLOUD_STORAGE_UNAVAILABLE"})
    except BotoCoreError as exc:
        logger.warning("Cloud request failed: route=%s error=%s", route, type(exc).__name__)
        return response(503, {"detail": "CLOUD_STORAGE_UNAVAILABLE"})
