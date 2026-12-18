"""Cloud repository: compact DynamoDB history, full results in S3.

The small MVP worker polls a status index. A production queue can replace this
without moving history back to the application server.
"""
import json
import time
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid4, uuid5

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.config import Config
from botocore.exceptions import ClientError

from .db import now
from .models import RecordingContext


def to_dynamo(value):
    return json.loads(json.dumps(value, allow_nan=False), parse_float=Decimal)


def from_dynamo(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: from_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [from_dynamo(v) for v in value]
    return value


class DynamoDatabase:
    def __init__(self, settings, storage):
        self.settings, self.storage = settings, storage
        # Boto3 resources are not shared between API and worker threads.
        import threading
        self.local = threading.local()

    def table(self, uploads=False):
        if not hasattr(self.local, "resource"):
            self.local.resource = boto3.resource("dynamodb", region_name=self.settings.aws_region,
                config=Config(connect_timeout=5, read_timeout=15, retries={"max_attempts": 2}))
        name = self.settings.dynamodb_uploads_table if uploads else self.settings.dynamodb_table
        return self.local.resource.Table(name)

    def create_upload(self, content_type):
        uid = str(uuid4())
        item = {"uploadId": uid, "id": uid, "object_key": f"raw/{uid}/source",
                "content_type": content_type, "ready": 0, "created_at": now()}
        self.table(True).put_item(Item=item, ConditionExpression="attribute_not_exists(uploadId)")
        return item

    def upload(self, uid):
        return self.table(True).get_item(Key={"uploadId": uid}, ConsistentRead=True).get("Item")

    def enqueue(self, request):
        aid = str(uuid5(NAMESPACE_URL, f"auto-doctor:{request.uploadId}"))
        timestamp = now()
        item = {"analysisId": aid, "vehicleId": request.vehicleId, "uploadId": str(request.uploadId),
                "recordingContext": request.recordingContext.model_dump(), "createdAt": timestamp,
                "createdAtId": f"{timestamp}#{aid}", "updatedAt": timestamp,
                "processingStatus": "QUEUED", "leaseUntil": 0}
        try:
            self.table().put_item(Item=to_dynamo(item), ConditionExpression="attribute_not_exists(analysisId)")
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            existing = self.table().get_item(Key={"analysisId": aid}, ConsistentRead=True)["Item"]
            if (existing["vehicleId"] != request.vehicleId
                    or RecordingContext.model_validate(from_dynamo(existing["recordingContext"])) != request.recordingContext):
                raise ValueError("UPLOAD_ALREADY_USED") from exc
        return aid

    def recover(self):
        # Only expired claims are failed; never invalidate another live worker.
        self.expire_claims()

    def expire_claims(self):
        current = int(time.time())
        rows = self.table().query(IndexName="status-lease-index", Limit=25,
            KeyConditionExpression=Key("processingStatus").eq("PROCESSING") & Key("leaseUntil").lt(current))["Items"]
        for row in rows:
            try:
                self.table().update_item(Key={"analysisId": row["analysisId"]},
                    UpdateExpression="SET processingStatus=:failed, errorCode=:error, updatedAt=:updated REMOVE leaseUntil, claimToken",
                    ConditionExpression="processingStatus=:processing AND leaseUntil < :current",
                    ExpressionAttributeValues={":failed": "FAILED", ":error": "WORKER_INTERRUPTED", ":updated": now(), ":processing": "PROCESSING", ":current": current})
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise

    def claim(self):
        self.expire_claims()
        rows = self.table().query(IndexName="status-lease-index", Limit=10,
            KeyConditionExpression=Key("processingStatus").eq("QUEUED"))["Items"]
        for row in rows:
            token = str(uuid4())
            try:
                response = self.table().update_item(Key={"analysisId": row["analysisId"]},
                    UpdateExpression="SET processingStatus=:processing, leaseUntil=:lease, claimToken=:token, updatedAt=:updated",
                    ConditionExpression="processingStatus=:queued",
                    ExpressionAttributeValues={":processing": "PROCESSING", ":queued": "QUEUED", ":lease": int(time.time()) + 900, ":token": token, ":updated": now()},
                    ReturnValues="ALL_NEW")
                item = from_dynamo(response["Attributes"])
                return {"id": item["analysisId"], "vehicle_id": item["vehicleId"], "upload_id": item["uploadId"],
                        "created_at": item["createdAt"], "context": json.dumps(item["recordingContext"]), "claim_token": token}
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
        return None

    def finish(self, aid, result=None, error=None, claim_token=None):
        values = {":status": "FAILED" if error else "COMPLETED", ":updated": now(),
                  ":error": error, ":processing": "PROCESSING", ":token": claim_token}
        expression = "SET processingStatus=:status, updatedAt=:updated, errorCode=:error"
        if result:
            features = result["features"]
            metadata = {"reportKey": result["reportKey"], "audioKey": result["audioKey"],
                "processedKey": result["processedKey"], "diagnosisStatus": result["assessment"]["status"],
                "anomalyScore": None, "modelVersion": result["assessment"]["modelVersion"],
                "summary": result["report"]["summary"], "recommendations": result["report"]["recommendedChecks"],
                "dominantFrequency": features["dominantFrequencyHz"], "rms": features["rms"],
                "featureSummary": {k: features[k] for k in ("rms", "dominantFrequencyHz", "spectralCentroidHz", "sampleRate",
                                                              # Needed to compare later recordings with this one (baseline.py).
                                                              "durationSeconds", "clippingRatio", "spectralProfile", "tonalPeaks",
                                                              "inferredOperatingState")
                                   if k in features},
                "preprocessingVersion": result["preprocessingVersion"], "pipelineVersion": result["pipelineVersion"],
                "reportProvider": result["reportProvider"],
                "baselineEligible": result["comparison"].get("baseline", {}).get("status") == "CONFIRMATION_REQUIRED",
                "referenceAnalysisIds": [r["analysisId"] for r in result["comparison"]["references"]]}
            # Attribute names are aliased, including names that DynamoDB reserves.
            names = {}
            for i, (key, value) in enumerate(metadata.items()):
                names[f"#f{i}"] = key
                values[f":v{i}"] = value
                expression += f", #f{i}=:v{i}"
        else:
            names = {}
        kwargs = {"ExpressionAttributeNames": names} if names else {}
        self.table().update_item(Key={"analysisId": aid},
            UpdateExpression=expression + " REMOVE leaseUntil, claimToken",
            ConditionExpression="processingStatus=:processing AND claimToken=:token",
            ExpressionAttributeValues=to_dynamo(values), **kwargs)

    def public(self, item, detail=False):
        item = from_dynamo(item)
        result = None
        if item["processingStatus"] == "COMPLETED":
            result = {"features": item["featureSummary"], "assessment": {"status": item["diagnosisStatus"], "modelVersion": item.get("modelVersion")},
                      "report": {"summary": item["summary"], "recommendedChecks": item["recommendations"]},
                      "preprocessingVersion": item["preprocessingVersion"], "pipelineVersion": item["pipelineVersion"],
                      "reportKey": item["reportKey"], "reportProvider": item["reportProvider"]}
            if detail:
                result = self.storage.load_report(item["reportKey"])
        return {"baselineConfirmedAt": item.get("baselineConfirmedAt"), "analysisId": item["analysisId"], "vehicleId": item["vehicleId"], "uploadId": item["uploadId"],
                "recordingContext": item["recordingContext"], "status": item["processingStatus"], "result": result,
                "errorCode": item.get("errorCode"), "createdAt": item["createdAt"], "updatedAt": item["updatedAt"]}

    def analysis(self, aid):
        item = self.table().get_item(Key={"analysisId": aid}, ConsistentRead=True).get("Item")
        return self.public(item, detail=True) if item else None

    def confirm_baseline(self, aid):
        try:
            self.table().update_item(Key={"analysisId": aid},
                UpdateExpression="SET baselineConfirmedAt=:now",
                ConditionExpression="processingStatus=:completed AND baselineEligible=:eligible AND attribute_not_exists(baselineConfirmedAt)",
                ExpressionAttributeValues={":now": now(), ":completed": "COMPLETED", ":eligible": True})
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def baselines(self, vehicle_id, before):
        kwargs = {"IndexName": "vehicle-history-index", "ScanIndexForward": False,
                  "KeyConditionExpression": Key("vehicleId").eq(vehicle_id) & Key("createdAtId").lt(before),
                  "FilterExpression": Attr("baselineConfirmedAt").exists()}
        items = []
        while True:
            response = self.table().query(**kwargs)
            items.extend(response["Items"])
            if not response.get("LastEvaluatedKey"):
                return [self.public(item) for item in items]
            kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    def history(self, vehicle_id, limit, offset, before=None):
        condition = Key("vehicleId").eq(vehicle_id)
        if before:
            condition &= Key("createdAtId").lt(before)
        kwargs = {"IndexName": "vehicle-history-index", "KeyConditionExpression": condition,
                  "ScanIndexForward": False, "Limit": min(limit + offset, 100)}
        items = []
        while len(items) < limit + offset:
            response = self.table().query(**kwargs)
            items.extend(response["Items"])
            if not response.get("LastEvaluatedKey"):
                break
            kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
            kwargs["Limit"] = min(limit + offset - len(items), 100)
        return [self.public(item) for item in items[offset:offset + limit]]
