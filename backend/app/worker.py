import logging
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from .assessment import assessment_reference_sets, comparison_audio, summarize_assessment
from .audio import extract_features
from .baseline import baseline_comparison, recording_state
from .models import SampleContext, TARGET_STATES
from .report import generate_report
from .comparison import compare_history, PREPROCESSING_VERSION

logger = logging.getLogger(__name__)
PUBLIC_ERRORS = {"AUDIO_DECODE_FAILED", "AUDIO_TOO_SHORT", "AUDIO_TOO_LONG", "INVALID_AUDIO", "AUDIO_SILENT", "INVALID_FILE_SIZE"}


class Worker:
    def __init__(self, db, storage, settings):
        self.db, self.storage, self.settings = db, storage, settings
        self.mock = settings.assessment_mode == "mock"
        self.assessment_references = assessment_reference_sets(settings) if settings.assessment_mode != "off" else {}
        self.stop = Event()
        self.thread = Thread(target=self.run, daemon=True)

    def start(self):
        self.db.recover()
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=150)

    def run(self):
        while not self.stop.is_set():
            try:
                job = self.db.claim()
                if job:
                    self.process(job)
                else:
                    self.stop.wait(3 if self.settings.database_mode == "dynamodb" else 0.25)
            except Exception:
                logger.exception("Worker polling failed")
                self.stop.wait(1)

    def process(self, job):
        aid = job["id"]
        try:
            upload = self.db.upload(job["upload_id"])
            context = json.loads(job["context"])
            target = context.get("targetSystem")
            if (target is None and self.mock and len(self.assessment_references) == 1
                    and self.settings.assessment_reference_dir is None):
                # Preserve the original single-file mock mode for older clients.
                default = next(iter(self.assessment_references))
                if context.get("operatingState") in TARGET_STATES[default]:
                    target = default
            with TemporaryDirectory(prefix="auto-doctor-") as tmp:
                source, wav = Path(tmp) / "source", Path(tmp) / "normalized.wav"
                self.storage.download(upload["object_key"], source)
                infer_situation = target is None and "operatingState" in context and context["operatingState"] is None
                features = extract_features(source, wav, self.settings, target=target, infer_situation=infer_situation)
                inference = features.pop("situationInference", None)
                if inference is not None:
                    target = inference["targetSystem"]
                    if inference["operatingState"]:
                        # Kept with the features so later recordings can find this one as their baseline.
                        features["inferredOperatingState"] = inference["operatingState"]
                processed_key = self.storage.save_wav(job["vehicle_id"], aid, wav)
            history = self.db.history(job["vehicle_id"], self.settings.history_candidates, 0, before=job["created_at"])
            comparison = compare_history(features, context, history, self.settings.history_references)
            assessment = {"status": "INSUFFICIENT_DATA", "modelVersion": None, "anomalyScore": None}
            if target is not None:
                sample_context = SampleContext.model_validate({key: context[key] for key in SampleContext.model_fields if key in context})
                if inference is not None:
                    sample_context.operatingState = inference["operatingState"]
                sample = comparison_audio(features, sample_context)
                assessment = summarize_assessment(target, sample, self.assessment_references.get(target), self.settings)
                if inference is not None:
                    assessment["analysisLimitations"].insert(0, "시동·공회전 구분은 녹음에서 추정한 조건이에요.")
            baseline = comparison["baseline"] = baseline_comparison(
                features, context, history, self.db.baselines(job["vehicle_id"], job["created_at"]))
            if baseline["status"] in {"NO_BASELINE", "BASELINE_RESET"}:
                if assessment.get("provider") == "NXTCLOUD_GPT" and assessment["status"] == "NORMAL_SUSPECTED":
                    baseline["status"] = "CONFIRMATION_REQUIRED"
                else:
                    baseline["status"] = "REGISTRATION_HELD"
                    baseline["assessmentStatus"] = assessment["status"]
            report, provider, warning = generate_report(features, self.settings, comparison, assessment,
                                                        {**context, "operatingState": recording_state(context, features)},
                                                        operating_state=context.get("operatingState"))
            if target is not None:
                observations = assessment["observedFeatures"]
                if assessment["provider"] != "NXTCLOUD_GPT":
                    label = "모의 판정 · 판단 불가" if self.mock else "음향 특징 · 차량 상태 판단 보류"
                    observations = [label, *observations]
                report["observedFeatures"] = [*observations, *report["observedFeatures"]][:10]
                report["analysisLimitations"] = [*assessment["analysisLimitations"], *report["analysisLimitations"]][:10]
            warnings = [warning] if warning else []
            if assessment.get("provider") == "LOCAL_FALLBACK":
                warnings.append("ASSESSMENT_GENERATION_FAILED")
            result = {"features": features, "assessment": assessment,
                      "report": report, "reportProvider": provider, "warnings": warnings,
                      "pipelineVersion": "1.1.0", "preprocessingVersion": PREPROCESSING_VERSION,
                      "comparison": comparison, "audioKey": upload["object_key"], "processedKey": processed_key,
                      "reportKey": f"reports/{job['vehicle_id']}/{aid}.json"}
            if inference is not None:
                result["situationInference"] = inference
            self.storage.save_report(aid, result)
            self.db.finish(aid, result=result, claim_token=job.get("claim_token"))
        except Exception as exc:
            logger.exception("Analysis failed analysisId=%s", aid)
            self.db.finish(aid, error=str(exc) if str(exc) in PUBLIC_ERRORS else "ANALYSIS_FAILED", claim_token=job.get("claim_token"))
