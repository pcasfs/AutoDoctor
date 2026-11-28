import json
import shutil

import boto3
from botocore.config import Config


class Storage:
    def __init__(self, settings):
        self.settings = settings
        self.root = settings.data_dir / "objects"
        self.root.mkdir(parents=True, exist_ok=True)
        self.s3 = boto3.client("s3", region_name=settings.aws_region,
                               config=Config(signature_version="s3v4", connect_timeout=5, read_timeout=30, retries={"max_attempts": 2})) if settings.storage_mode == "s3" else None

    def path(self, key):
        target = (self.root / key).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise ValueError("INVALID_OBJECT_KEY")
        return target

    def upload_target(self, upload):
        if self.s3:
            post = self.s3.generate_presigned_post(
                Bucket=self.settings.s3_bucket, Key=upload["object_key"],
                Fields={"Content-Type": upload["content_type"]},
                Conditions=[{"Content-Type": upload["content_type"]}, ["content-length-range", 1, self.settings.max_upload_bytes]],
                ExpiresIn=900)
            return {"method": "POST", "url": post["url"], "fields": post["fields"], "expiresIn": 900}
        return {"method": "PUT", "url": f"/uploads/{upload['id']}/content", "headers": {"Content-Type": upload["content_type"]}}

    def check(self, upload):
        if self.s3:
            head = self.s3.head_object(Bucket=self.settings.s3_bucket, Key=upload["object_key"])
            size = head["ContentLength"]
            if head.get("ContentType") != upload["content_type"]:
                raise ValueError("CONTENT_TYPE_MISMATCH")
        else:
            if not upload["ready"]:
                raise ValueError("UPLOAD_NOT_READY")
            size = self.path(upload["object_key"]).stat().st_size
        if not 0 < size <= self.settings.max_upload_bytes:
            raise ValueError("INVALID_FILE_SIZE")

    def download(self, key, destination):
        if self.s3:
            response = self.s3.get_object(Bucket=self.settings.s3_bucket, Key=key)
            body = response["Body"]
            try:
                with open(destination, "wb") as f:
                    size = 0
                    for chunk in body.iter_chunks(1024 * 1024):
                        size += len(chunk)
                        if size > self.settings.max_upload_bytes:
                            raise ValueError("INVALID_FILE_SIZE")
                        f.write(chunk)
            finally:
                body.close()
        else:
            shutil.copyfile(self.path(key), destination)

    def load_report(self, key):
        if self.s3:
            response = self.s3.get_object(Bucket=self.settings.s3_bucket, Key=key)
            body = response["Body"]
            try:
                return json.loads(body.read())
            finally:
                body.close()
        return json.loads(self.path(key).read_text(encoding="utf-8"))

    def save_wav(self, vehicle_id, aid, source):
        key = f"processed/{vehicle_id}/{aid}.wav"
        if self.s3:
            self.s3.upload_file(str(source), self.settings.s3_bucket, key, ExtraArgs={"ContentType": "audio/wav"})
        else:
            target = self.path(key)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        return key

    def save_report(self, aid, result):
        key = result.get("reportKey", f"reports/{aid}.json")
        data = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if self.s3:
            self.s3.put_object(Bucket=self.settings.s3_bucket, Key=key, Body=data, ContentType="application/json")
        else:
            target = self.path(key)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return key
