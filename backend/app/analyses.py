import logging

from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)


class AnalysisSubmissionError(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code


def confirm_baseline(db, aid):
    analysis = db.analysis(aid)
    if analysis is None:
        raise AnalysisSubmissionError(404, "ANALYSIS_NOT_FOUND")
    result = analysis.get("result") or {}
    assessment = result.get("assessment", {})
    if (analysis["status"] != "COMPLETED"
            or result.get("comparison", {}).get("baseline", {}).get("status") != "CONFIRMATION_REQUIRED"
            or assessment.get("provider") != "NXTCLOUD_GPT" or assessment.get("status") != "NORMAL_SUSPECTED"):
        raise AnalysisSubmissionError(409, "BASELINE_NOT_ELIGIBLE")
    if not analysis.get("baselineConfirmedAt"):
        db.confirm_baseline(aid)
        analysis = db.analysis(aid)
    if not analysis or not analysis.get("baselineConfirmedAt"):
        raise AnalysisSubmissionError(409, "BASELINE_NOT_ELIGIBLE")
    return analysis


def submit_analysis(db, storage, request):
    upload = db.upload(str(request.uploadId))
    if not upload:
        raise AnalysisSubmissionError(404, "UPLOAD_NOT_FOUND")

    try:
        storage.check(upload)
        analysis_id = db.enqueue(request)
    except ValueError as exc:
        raise AnalysisSubmissionError(409, str(exc)) from exc
    except FileNotFoundError as exc:
        raise AnalysisSubmissionError(409, "UPLOAD_NOT_READY") from exc
    except ClientError as exc:
        logger.warning("Analysis submission failed: operation=%s code=%s",
                       exc.operation_name, exc.response.get("Error", {}).get("Code", "Unknown"))
        raise AnalysisSubmissionError(502, "STORAGE_UNAVAILABLE_OR_UPLOAD_MISSING") from exc
    except BotoCoreError as exc:
        logger.warning("Analysis submission failed: %s", type(exc).__name__)
        raise AnalysisSubmissionError(502, "STORAGE_UNAVAILABLE_OR_UPLOAD_MISSING") from exc

    return {"analysisId": analysis_id, "statusUrl": f"/analyses/{analysis_id}"}
