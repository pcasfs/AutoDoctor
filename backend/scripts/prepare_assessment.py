"""Build a reference set or an audio assessment request without calling a model."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import Field

from app.assessment import FEATURE_VERSIONS, AssessmentReferences, assessment_input, comparison_audio
from app.audio import extract_features
from app.config import Settings
from app.models import SampleContext, StrictModel, TARGET_LABELS


class SampleContexts(StrictModel):
    normalReference: SampleContext = Field(default_factory=SampleContext)
    abnormalReference: SampleContext = Field(default_factory=SampleContext)
    test: SampleContext = Field(default_factory=SampleContext)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=TARGET_LABELS, default="drive_belt_system")
    parser.add_argument("--normal", type=Path, required=True)
    parser.add_argument("--abnormal", type=Path, required=True)
    parser.add_argument("--test", type=Path, help="Omit to generate a reference file for the worker")
    parser.add_argument("--contexts", type=Path, help="JSON with normalReference, abnormalReference and test contexts")
    parser.add_argument("--output", type=Path, help="Path for a new JSON file. Defaults to stdout.")
    args = parser.parse_args()

    try:
        contexts = SampleContexts()
        if args.contexts:
            contexts = SampleContexts.model_validate_json(args.contexts.read_text(encoding="utf-8-sig"))
        settings = Settings(_env_file=None, storage_mode="local", database_mode="sqlite",
                            report_mode="local", assessment_mode="off")
        inputs = {"normalReference": args.normal, "abnormalReference": args.abnormal}
        if args.test:
            inputs["test"] = args.test

        with TemporaryDirectory(prefix="auto-doctor-assessment-") as directory:
            normalized = Path(directory) / "normalized.wav"
            samples = {}
            for role, source in inputs.items():
                try:
                    features = extract_features(source, normalized, settings, target=args.target)
                except ValueError as exc:
                    raise ValueError(f"{role}: {exc}") from exc
                samples[role] = comparison_audio(features, getattr(contexts, role))

        test = samples.pop("test", None)
        references = AssessmentReferences(targetSystem=args.target, featureVersion=FEATURE_VERSIONS[args.target], **samples)
        payload = assessment_input(references, test) if test is not None else references
        content = payload.model_dump_json(indent=2) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as output:
                output.write(content)
        else:
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8")
            print(content, end="")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
