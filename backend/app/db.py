import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from .models import RecordingContext


def now():
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS uploads (
                    id TEXT PRIMARY KEY, object_key TEXT NOT NULL,
                    content_type TEXT NOT NULL, ready INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS analyses (
                    id TEXT PRIMARY KEY, upload_id TEXT NOT NULL UNIQUE,
                    vehicle_id TEXT NOT NULL, context TEXT NOT NULL,
                    status TEXT NOT NULL, result TEXT, error TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS vehicle_history ON analyses(vehicle_id, created_at);
            """)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def create_upload(self, content_type):
        uid = str(uuid4())
        key = f"raw/{uid}/source"
        with self.connect() as c:
            c.execute("INSERT INTO uploads VALUES (?,?,?,0,?)", (uid, key, content_type, now()))
        return self.upload(uid)

    def upload(self, uid):
        with self.connect() as c:
            row = c.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
        return dict(row) if row else None

    def mark_ready(self, uid):
        with self.connect() as c:
            c.execute("UPDATE uploads SET ready=1 WHERE id=?", (uid,))

    def enqueue(self, request):
        uid = str(request.uploadId)
        context = request.recordingContext.model_dump_json()
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM analyses WHERE upload_id=?", (uid,)).fetchone()
            if row:
                if (row["vehicle_id"] != request.vehicleId
                        or RecordingContext.model_validate_json(row["context"]) != request.recordingContext):
                    raise ValueError("UPLOAD_ALREADY_USED")
                return row["id"]
            aid = str(uuid4())
            timestamp = now()
            c.execute("INSERT INTO analyses VALUES (?,?,?,?, 'QUEUED',NULL,NULL,?,?)",
                      (aid, uid, request.vehicleId, context, timestamp, timestamp))
        return aid

    def recover(self):
        with self.connect() as c:
            c.execute("UPDATE analyses SET status='FAILED', error='WORKER_INTERRUPTED', updated_at=? WHERE status='PROCESSING'", (now(),))

    def claim(self):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM analyses WHERE status='QUEUED' ORDER BY created_at LIMIT 1").fetchone()
            if not row:
                return None
            c.execute("UPDATE analyses SET status='PROCESSING', updated_at=? WHERE id=?", (now(), row["id"]))
        return dict(row)

    def finish(self, aid, result=None, error=None, claim_token=None):
        with self.connect() as c:
            c.execute("UPDATE analyses SET status=?, result=?, error=?, updated_at=? WHERE id=?",
                      ("FAILED" if error else "COMPLETED", json.dumps(result, ensure_ascii=False, allow_nan=False) if result else None, error, now(), aid))

    @staticmethod
    def public(row):
        result = json.loads(row["result"]) if row["result"] else None
        return {"baselineConfirmedAt": (result or {}).get("baselineConfirmedAt"), "analysisId": row["id"], "vehicleId": row["vehicle_id"],
                "uploadId": row["upload_id"], "recordingContext": json.loads(row["context"]),
                "status": row["status"], "result": result,
                "errorCode": row["error"], "createdAt": row["created_at"], "updatedAt": row["updated_at"]}

    def analysis(self, aid):
        with self.connect() as c:
            row = c.execute("SELECT * FROM analyses WHERE id=?", (aid,)).fetchone()
        return self.public(row) if row else None

    def confirm_baseline(self, aid):
        with self.connect() as c:
            c.execute("""UPDATE analyses SET result=json_set(result, '$.baselineConfirmedAt', ?)
                         WHERE id=? AND status='COMPLETED'
                         AND json_extract(result, '$.comparison.baseline.status')='CONFIRMATION_REQUIRED'
                         AND json_extract(result, '$.baselineConfirmedAt') IS NULL""", (now(), aid))

    def baselines(self, vehicle_id, before):
        with self.connect() as c:
            rows = c.execute("""SELECT * FROM analyses WHERE vehicle_id=? AND created_at < ?
                                AND json_extract(result, '$.baselineConfirmedAt') IS NOT NULL
                                ORDER BY created_at DESC, id DESC""", (vehicle_id, before)).fetchall()
        return [self.public(row) for row in rows]

    def history(self, vehicle_id, limit, offset, before=None):
        with self.connect() as c:
            rows = c.execute("SELECT * FROM analyses WHERE vehicle_id=? AND (? IS NULL OR created_at < ?) ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?", (vehicle_id, before, before, limit, offset)).fetchall()
        return [self.public(row) for row in rows]
