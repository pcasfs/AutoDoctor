import json
from types import SimpleNamespace

import pytest

from app import claude_ai, report
from app.claude_ai import ClaudeReport, rule_triage, triage
from app.config import Settings
from app.models import RecordingContext, TARGET_STATES

FEATURES = {"durationSeconds": 10, "dominantFrequencyHz": 62.5, "clippingRatio": 0.0, "sampleRate": 16000}


@pytest.mark.parametrize("status,light", [("ABNORMAL_SUSPECTED", "SHOP"), ("NORMAL_SUSPECTED", "WATCH"),
                                          ("INSUFFICIENT_DATA", "RERECORD"), (None, "RERECORD")])
def test_traffic_light_is_rule_based(status, light):
    assert report.traffic_light(FEATURES, {"status": status}) == light


def test_clipping_forces_rerecord():
    assert report.traffic_light({**FEATURES, "clippingRatio": 0.2}, {"status": "ABNORMAL_SUSPECTED"}) == "RERECORD"


@pytest.mark.parametrize("symptom,target", [("시동 걸 때 딸깍 소리만 나요", "starter_motor"),
                                            ("스타트 버튼 누르면 위이잉 헛도는 소리만 나요", "starter_motor"),
                                            ("에어컨 켜면 끼익 소리", "drive_belt_system"),
                                            ("시동 걸고 나서 계속 끼이익 소리가 나요", "drive_belt_system"),
                                            ("냉간 시동 직후에 자갈 굴러가는 소리가 나요", "timing_chain"),
                                            ("신호 대기 중 차가 덜덜 떨려요", "ignition_idle"),
                                            ("시동은 걸리는데 엔진 소리가 불규칙하게 퉁퉁거려요", "ignition_idle"),
                                            ("라이트 켜면 엔진룸에서 우웅 하는 소리가 커져요", "alternator")])
def test_rule_triage(symptom, target):
    result = rule_triage(symptom)
    assert result.recommendedTarget == target
    assert result.operatingState in TARGET_STATES[target]
    assert 1 <= len(result.suspects) <= 3


@pytest.mark.parametrize("symptom", ["브레이크 밟을 때 끼익 소리가 나요", "과속방지턱 넘을 때 뒤쪽에서 쿵쿵 소리가 나요",
                                     "시속 80 넘으면 차체가 떨리고 웅 소리가 나요"])
def test_rule_triage_does_not_guess_outside_the_engine_bay(symptom):
    result = rule_triage(symptom)
    assert result.suspects == [] and result.recommendedTarget is None and result.operatingState is None
    assert result.scopeNote and result.followUpQuestion and result.recordingGuide == []


def test_claude_triage_answers_are_made_consistent(monkeypatch):
    suspect = claude_ai.Suspect(targetSystem="starter_motor", reason="r")
    answers = iter([
        claude_ai.TriageResult(suspects=[suspect] * 4, recommendedTarget="starter_motor", operatingState="IDLE",
                               followUpQuestion="q", recordingGuide=["a", "b", "c", "d"], scopeNote="무시할 말"),
        claude_ai.TriageResult(suspects=[], recommendedTarget="drive_belt_system", operatingState="IDLE",
                               followUpQuestion="", recordingGuide=["a"], scopeNote=None),
    ])
    monkeypatch.setattr(claude_ai, "_parse", lambda *a, **k: next(answers))
    inside, provider = triage("시동 때 소리", api_key="test")
    assert provider == "CLAUDE" and inside["operatingState"] == "STARTUP" and inside["scopeNote"] is None
    assert len(inside["suspects"]) == 3 and len(inside["recordingGuide"]) == 3
    outside, _ = triage("브레이크 소리", api_key="test")
    assert outside["recommendedTarget"] is None and outside["operatingState"] is None and outside["recordingGuide"] == []
    assert outside["scopeNote"] and outside["followUpQuestion"]


def test_gateway_triage_comes_before_the_claude_key(monkeypatch):
    reply = {"suspects": [{"targetSystem": "starter_motor", "reason": "r"}], "recommendedTarget": "starter_motor",
             "operatingState": "IDLE", "followUpQuestion": "q", "recordingGuide": ["a"], "scopeNote": None}
    seen = {}

    def post(key, body, timeout):
        seen.update(key=key, model=body["model"], system=body["messages"][0]["content"])
        return json.dumps(reply)

    monkeypatch.setattr(claude_ai, "_gateway_post", post)
    monkeypatch.setattr(claude_ai, "_parse", lambda *a, **k: pytest.fail("the gateway route comes first"))
    result, provider = triage("시동 때 딸깍", api_key="claude", gateway_key="gateway")
    assert provider == "NXTCLOUD_GPT" and result["operatingState"] == "STARTUP"
    assert seen["key"] == "gateway" and seen["model"] == claude_ai.GATEWAY_MODEL and "recordingGuide" in seen["system"]


def test_gateway_triage_failure_uses_rules(monkeypatch):
    monkeypatch.setattr(claude_ai, "_gateway_post", lambda *a: "not json")
    result, provider = triage("시동 걸 때 딸깍 소리만 나요", gateway_key="gateway")
    assert provider == "RULES" and result["recommendedTarget"] == "starter_motor"


def test_triage_without_key_uses_rules():
    result, provider = triage("끼익 소리가 나요")
    assert provider == "RULES" and result["recommendedTarget"] == "drive_belt_system"


def test_triage_falls_back_when_claude_fails(monkeypatch):
    monkeypatch.setattr(claude_ai, "_parse", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    _, provider = triage("끼익", api_key="test")
    assert provider == "RULES"


def test_personalization_fields_are_optional_and_validated():
    assert RecordingContext().driverLevel == "beginner"
    with pytest.raises(ValueError):
        RecordingContext(driverLevel="expert")
    with pytest.raises(ValueError):
        RecordingContext(symptom="x" * 301)


def test_claude_report_keeps_rule_light_and_backend_limits(monkeypatch):
    seen = {}

    def fake(api_key, model, report_input, level):
        seen.update(report_input=report_input, level=level)
        return ClaudeReport(summary="요약", observedFeatures=["주요 주파수 62.5Hz: 엔진이 1초에 약 62번 도는 소리예요."],
                            analysisLimitations=["한계"], recommendedChecks=["확인"], driverExplanation="쉬운 설명",
                            mechanicNote="정비사용 요약", nextActions=["다시 녹음"])

    monkeypatch.setattr(report, "claude_report", fake)
    settings = Settings(_env_file=None, report_mode="claude", api_key="app", anthropic_api_key="key")
    out, provider, warning = report.generate_report(
        FEATURES, settings, None, {"status": "ABNORMAL_SUSPECTED", "provider": "MOCK"},
        {"symptom": "끼익", "driverLevel": "experienced", "targetSystem": "drive_belt_system"})
    assert provider == "CLAUDE" and warning is None
    assert out["trafficLight"] == "SHOP" and out["nextActions"][0] == report.LIGHT_REASONS["ABNORMAL_REFERENCE"][1]
    assert "spectralProfile" not in seen["report_input"]["currentFeatures"]
    assert out["mechanicNote"] == "정비사용 요약" and len(out["analysisLimitations"]) >= 3
    assert seen["level"] == "experienced" and seen["report_input"]["driver"]["symptom"] == "끼익"


def test_claude_report_failure_falls_back(monkeypatch):
    monkeypatch.setattr(report, "claude_report", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    settings = Settings(_env_file=None, report_mode="claude", api_key="app", anthropic_api_key="key")
    out, provider, warning = report.generate_report(FEATURES, settings)
    assert provider == "LOCAL_FALLBACK" and warning == "REPORT_GENERATION_FAILED"
    assert out["trafficLight"] == "RERECORD" and out["nextActions"]


def test_claude_mode_requires_key():
    with pytest.raises(ValueError):
        Settings(_env_file=None, report_mode="claude", api_key="app", anthropic_api_key="")


def test_lambda_triage_route(monkeypatch):
    import lambda_handler
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    event = {"version": "2.0", "routeKey": "POST /triage", "body": json.dumps({"symptom": "시동 때 딸깍"})}
    res = lambda_handler.handler(event, SimpleNamespace())
    body = json.loads(res["body"])
    assert res["statusCode"] == 200 and body["provider"] == "RULES" and body["recommendedTarget"] == "starter_motor"

    monkeypatch.setenv("LLM_API_KEY", "gateway")
    monkeypatch.setattr(claude_ai, "_gateway_post", lambda key, body, timeout: json.dumps({
        "suspects": [{"targetSystem": "alternator", "reason": "r"}], "recommendedTarget": "alternator",
        "operatingState": "IDLE", "followUpQuestion": "q", "recordingGuide": ["a"], "scopeNote": None}))
    body = json.loads(lambda_handler.handler(event, SimpleNamespace())["body"])
    assert body["provider"] == "NXTCLOUD_GPT" and body["recommendedTarget"] == "alternator"
