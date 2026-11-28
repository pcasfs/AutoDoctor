import logging
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from .audio import extract_features
from .report import generate_report
from .comparison import compare_history, PREPROCESSING_VERSION

logger = logging.getLogger(__name__)
PUBLIC_ERRORS = {"AUDIO_DECODE_FAILED", "AUDIO_TOO_SHORT", "AUDIO_TOO_LONG", "INVALID_AUDIO", "AUDIO_SILENT", "INVALID_FILE_SIZE"}


class Worker:
    def __init__(self, db, storage, settings):
        self.db, self.storage, self.settings = db, storage, settings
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
            with TemporaryDirectory(prefix="auto-doctor-") as tmp:
                source, wav = Path(tmp) / "source", Path(tmp) / "normalized.wav"
                self.storage.download(upload["object_key"], source)
                features = extract_features(source, wav, self.settings)
                processed_key = self.storage.save_wav(job["vehicle_id"], aid, wav)
            history = self.db.history(job["vehicle_id"], self.settings.history_candidates, 0, before=job["created_at"])
            comparison = compare_history(features, json.loads(job["context"]), history, self.settings.history_references)
            report, provider, warning = generate_report(features, self.settings, comparison)
            result = {"features": features, "assessment": {"status": "INSUFFICIENT_DATA", "modelVersion": None, "anomalyScore": None},
                      "report": report, "reportProvider": provider, "warnings": [warning] if warning else [],
                      "pipelineVersion": "1.1.0", "preprocessingVersion": PREPROCESSING_VERSION,
                      "comparison": comparison, "audioKey": upload["object_key"], "processedKey": processed_key,
                      "reportKey": f"reports/{job['vehicle_id']}/{aid}.json"}
            self.storage.save_report(aid, result)
            self.db.finish(aid, result=result, claim_token=job.get("claim_token"))
        except Exception as exc:
            logger.exception("Analysis failed analysisId=%s", aid)
            self.db.finish(aid, error=str(exc) if str(exc) in PUBLIC_ERRORS else "ANALYSIS_FAILED", claim_token=job.get("claim_token"))
