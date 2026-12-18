import hmac
import os
import logging
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader
from fastapi.responses import JSONResponse

from .analyses import AnalysisSubmissionError, confirm_baseline, submit_analysis
from .config import Settings
from .db import Database
from .dynamo import DynamoDatabase
from .claude_ai import triage
from .models import AnalysisRequest, TriageRequest, UploadRequest
from .storage import Storage
from .uploads import issue_upload
from .worker import Worker


def create_app(settings=None):
    settings = settings or Settings()
    storage = Storage(settings)
    db = DynamoDatabase(settings, storage) if settings.database_mode == "dynamodb" else Database(settings.data_dir / "app.sqlite3")
    worker = Worker(db, storage, settings)

    @asynccontextmanager
    async def lifespan(app):
        worker.start()
        yield
        worker.close()

    app = FastAPI(title="Auto Doctor Backend", version="0.1.0", lifespan=lifespan)

    async def cloud_error(request, exc):
        logging.getLogger(__name__).error("Cloud storage operation failed", exc_info=exc)
        return JSONResponse(status_code=503, content={"detail": "CLOUD_STORAGE_UNAVAILABLE"})

    app.add_exception_handler(ClientError, cloud_error)
    app.add_exception_handler(BotoCoreError, cloud_error)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type", "X-API-Key"])
    key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

    def authorize(key: str | None = Security(key_header)):
        if settings.api_key and (not key or not hmac.compare_digest(key, settings.api_key)):
            raise HTTPException(401, "INVALID_API_KEY")

    secured = [Depends(authorize)]

    @app.get("/health")
    def health():
        return {"status": "ok", "storageMode": settings.storage_mode, "reportMode": settings.report_mode, "databaseMode": settings.database_mode}

    @app.post("/uploads", status_code=201, dependencies=secured)
    def create_upload(body: UploadRequest):
        return issue_upload(db, storage, body, settings.max_upload_bytes)

    @app.put("/uploads/{upload_id}/content", dependencies=secured)
    async def put_content(upload_id: UUID, request: Request):
        if storage.s3:
            raise HTTPException(409, "USE_S3_UPLOAD_URL")
        upload = db.upload(str(upload_id))
        if not upload:
            raise HTTPException(404, "UPLOAD_NOT_FOUND")
        if upload["ready"]:
            raise HTTPException(409, "UPLOAD_ALREADY_COMPLETED")
        if request.headers.get("content-type", "").split(";")[0] != upload["content_type"]:
            raise HTTPException(415, "CONTENT_TYPE_MISMATCH")
        target = storage.path(upload["object_key"])
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(str(uuid4()) + ".part")
        size = 0
        try:
            with temporary.open("wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > settings.max_upload_bytes:
                        raise HTTPException(413, "FILE_TOO_LARGE")
                    f.write(chunk)
            if not size:
                raise HTTPException(422, "EMPTY_FILE")
            # Hard-link is atomic and refuses to overwrite concurrent uploads.
            try:
                os.link(temporary, target)
            except FileExistsError:
                raise HTTPException(409, "UPLOAD_ALREADY_COMPLETED")
            db.mark_ready(str(upload_id))
        finally:
            temporary.unlink(missing_ok=True)
        return {"uploadId": str(upload_id), "bytes": size, "status": "UPLOADED"}

    @app.post("/triage", dependencies=secured)
    def ai_triage(body: TriageRequest):
        result, provider = triage(body.symptom, body.vehicleModel, body.mileageKm,
                                  api_key=settings.anthropic_api_key.get_secret_value().strip(),
                                  model=settings.claude_model,
                                  gateway_key=settings.llm_api_key.get_secret_value().strip())
        return {**result, "provider": provider}

    @app.post("/analyses", status_code=202, dependencies=secured)
    def analyse(body: AnalysisRequest):
        try:
            return submit_analysis(db, storage, body)
        except AnalysisSubmissionError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.post("/analyses/{analysis_id}/baseline", dependencies=secured)
    def save_baseline(analysis_id: UUID):
        try:
            return confirm_baseline(db, str(analysis_id))
        except AnalysisSubmissionError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/analyses/{analysis_id}", dependencies=secured)
    def get_analysis(analysis_id: UUID):
        result = db.analysis(str(analysis_id))
        if not result:
            raise HTTPException(404, "ANALYSIS_NOT_FOUND")
        return result

    @app.get("/vehicles/{vehicle_id}/analyses", dependencies=secured)
    def history(vehicle_id: str, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=1000)):
        return {"items": db.history(vehicle_id, limit, offset), "limit": limit, "offset": offset}

    @app.get("/vehicles/{vehicle_id}/analyses/latest", dependencies=secured)
    def latest(vehicle_id: str):
        items = db.history(vehicle_id, 1, 0)
        if not items:
            raise HTTPException(404, "ANALYSIS_NOT_FOUND")
        return db.analysis(items[0]["analysisId"])

    return app
