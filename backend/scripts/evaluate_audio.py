"""Run the deployed audio pipeline on local test files and save comparable results."""

import argparse
import io
import json
import logging
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import Field, TypeAdapter

from app.assessment import (
    GPT_ASSESSMENT_MAX_TOKENS,
    GPT_MODEL_ID,
    assessment_reference_sets,
    comparison_audio,
    summarize_assessment,
)
from app.audio import extract_features
from app.comparison import PREPROCESSING_VERSION, compare_history
from app.config import Settings
from app.models import ASSESSMENT_LABELS, RecordingContext, StrictModel, TARGET_LABELS, TargetSystem
from app.claude_ai import GATEWAY_MODEL
from app.report import generate_report


class EvaluationContext(RecordingContext):
    targetSystem: TargetSystem


class Case(StrictModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    audio: Path
    expected: Literal["NORMAL_SUSPECTED", "ABNORMAL_SUSPECTED"] | None = None
    context: EvaluationContext


OUTCOMES = {
    "match": "라벨 일치", "mismatch": "라벨 불일치", "abstained": "모델 판단 불가",
    "api_error": "GPT 호출·응답 오류", "not_compared": "비교 미실행",
    "unlabeled": "후보 라벨 없음", "offline": "오프라인 점검", "audio_error": "음원 처리 실패",
}


def evaluate(case, source, normalized, references, settings):
    target = case.context.targetSystem
    row = {"id": case.id, "target": target, "expected": case.expected, "context": case.context.model_dump()}
    try:
        features = extract_features(source, normalized, settings, target=target)
    except (OSError, ValueError, RuntimeError) as exc:
        return {**row, "outcome": "audio_error", "diagnostics": [str(exc)]}

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.WARNING)
    app_logger = logging.getLogger("app")
    app_logger.addHandler(handler)
    try:
        assessment = summarize_assessment(target, comparison_audio(features, case.context), references, settings)
        comparison = compare_history(features, row["context"], [])
        report, provider, warning = generate_report(features, settings, comparison, assessment,
                                                    operating_state=case.context.operatingState)
    finally:
        app_logger.removeHandler(handler)
        handler.close()

    verdict = assessment["status"] if assessment["provider"] == "NXTCLOUD_GPT" else None
    if assessment["provider"] == "LOCAL_FALLBACK":
        outcome = "api_error"
    elif settings.assessment_mode == "off":
        outcome = "offline"
    elif verdict is None:
        outcome = "not_compared"
    elif verdict == "INSUFFICIENT_DATA":
        outcome = "abstained"
    elif case.expected is None:
        outcome = "unlabeled"
    else:
        outcome = "match" if case.expected == verdict else "mismatch"
    return {**row, "outcome": outcome, "verdict": verdict, "assessment": assessment,
            "reportProvider": provider, "reportWarning": warning, "report": report,
            "features": features, "diagnostics": stream.getvalue().splitlines()}


def markdown(rows):
    counts = Counter(row["outcome"] for row in rows)
    lines = ["# 카닥터 로컬 음원 평가", "", " · ".join(f"{OUTCOMES[k]} {v}건" for k, v in counts.items()), "",
             "| 검사 ID | 대상 | 후보 라벨 | 실제 GPT 판정 | 결과 | 보고서 제공자 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for row in rows:
        values = (row["id"], TARGET_LABELS[row["target"]], ASSESSMENT_LABELS.get(row["expected"], "미지정"),
                  ASSESSMENT_LABELS.get(row.get("verdict"), "없음"), OUTCOMES[row["outcome"]],
                  row.get("reportProvider", "없음"))
        lines.append("| " + " | ".join(values) + " |")
    for row in rows:
        lines.extend(["", f"## {row['id']}", ""])
        assessment = row.get("assessment", {})
        selection = assessment.get("referenceSelection")
        if selection:
            lines.extend([f"**선택한 참고음** · {selection['setId'] or '없음'}", ""])
            lines.extend(f"- {reason}" for reason in selection["reasons"])
            lines.append("")
        if assessment.get("reason"):
            lines.extend(["**GPT 근거**", "", assessment["reason"], ""])
        lines.extend(f"- {item}" for item in assessment.get("observedFeatures", []))
        lines.extend(f"- {item}" for item in assessment.get("analysisLimitations", []))
        lines.extend(f"- 오류 `{item}`" for item in row["diagnostics"])
        if "report" in row:
            report = row["report"]
            lines.extend(["", "**보고서**", "", report["summary"]])
            for key, title in (("observedFeatures", "관찰한 특징"), ("analysisLimitations", "해석의 한계"),
                               ("recommendedChecks", "권장 확인 사항")):
                lines.extend(["", f"### {title}", ""])
                lines.extend(f"- {item}" for item in report[key])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--references", type=Path, default=Path("data/assessment"))
    parser.add_argument("--output", type=Path, help="New directory for results.json and summary.md")
    parser.add_argument("--live", action="store_true", help="Call the configured gateway GPT API for the assessment and the report")
    args = parser.parse_args()

    try:
        cases = TypeAdapter(list[Case]).validate_json(args.manifest.read_text(encoding="utf-8-sig"))
        if not cases or len({case.id for case in cases}) != len(cases):
            raise ValueError("Manifest must contain cases with unique IDs")
        mode = "nxtcloud" if args.live else "off"
        settings = Settings(storage_mode="local", database_mode="sqlite", assessment_mode=mode,
                            report_mode="nxtcloud" if args.live else "local", api_key="local-evaluation",
                            assessment_reference_dir=args.references, assessment_reference_file=None)
        references = assessment_reference_sets(settings)
        started = datetime.now(timezone.utc)
        output = args.output or Path("data/evaluation") / started.strftime("%Y%m%dT%H%M%S%fZ")
        output.mkdir(parents=True)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")

    rows = []
    with TemporaryDirectory(prefix="auto-doctor-evaluation-") as tmp:
        normalized = Path(tmp) / "normalized.wav"
        for case in cases:
            row = evaluate(case, args.manifest.parent / case.audio, normalized, references.get(case.context.targetSystem), settings)
            rows.append(row)
            print(f"{case.id} · {OUTCOMES[row['outcome']]} · {row.get('reportProvider', '—')}", flush=True)

    results = {"startedAt": started.isoformat(), "mode": mode, "preprocessingVersion": PREPROCESSING_VERSION,
               "assessmentModel": GPT_MODEL_ID if args.live else None,
               "assessmentMaxTokens": GPT_ASSESSMENT_MAX_TOKENS if args.live else None,
               "reportModel": GATEWAY_MODEL if args.live else None, "cases": rows}
    (output / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "summary.md").write_text(markdown(rows), encoding="utf-8")
    print(output.resolve())


if __name__ == "__main__":
    main()
