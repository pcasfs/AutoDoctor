"""Send a real file or a synthetic test tone through the running API."""
import argparse
import io
import json
import os
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=Path)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--vehicle-id", default="demo-car")
    parser.add_argument("--rpm", type=int)
    parser.add_argument("--engine-warm", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--location", default="엔진룸 주변")
    args = parser.parse_args()
    if args.file:
        filename = args.file.name
        data = args.file.read_bytes()
        content_type = {".wav": "audio/wav", ".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".webm": "audio/webm", ".ogg": "audio/ogg", ".flac": "audio/flac"}[args.file.suffix.lower()]
    else:
        print("Synthetic 440 Hz test tone; NOT vehicle diagnosis data.")
        buffer = io.BytesIO()
        t = np.arange(32000) / 16000
        sf.write(buffer, 0.2 * np.sin(2 * np.pi * 440 * t), 16000, format="WAV")
        data, filename, content_type = buffer.getvalue(), "synthetic.wav", "audio/wav"
    headers = {"X-API-Key": os.environ["API_KEY"]} if os.environ.get("API_KEY") else {}
    with httpx.Client(base_url=args.base_url, headers=headers, timeout=60) as client:
        response = client.post("/uploads", json={"filename": filename, "contentType": content_type})
        response.raise_for_status()
        upload = response.json()
        target = upload["upload"]
        if target["method"] == "PUT":
            response = client.put(target["url"], content=data, headers=target["headers"])
        else:
            # Do not send the backend API key to S3.
            response = httpx.post(target["url"], data=target["fields"], files={"file": (filename, data, content_type)}, timeout=60)
        response.raise_for_status()
        response = client.post("/analyses", json={"vehicleId": args.vehicle_id, "uploadId": upload["uploadId"],
            "recordingContext": {"operatingState": "IDLE", "location": args.location, "rpm": args.rpm, "engineWarm": args.engine_warm}})
        response.raise_for_status()
        status_url = response.json()["statusUrl"]
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            response = client.get(status_url)
            response.raise_for_status()
            result = response.json()
            if result["status"] in {"COMPLETED", "FAILED"}:
                print(json.dumps(result, indent=2, ensure_ascii=False))
                if result["status"] == "FAILED":
                    raise SystemExit(1)
                return
            time.sleep(1)
        raise SystemExit("Analysis timed out; inspect the status API and server logs.")


if __name__ == "__main__":
    main()
