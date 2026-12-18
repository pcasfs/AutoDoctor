# 자동차 소리 점검 백엔드

자동차 공회전·시동 소리를 업로드하고 음향 특징을 추출해 같은 차량의 과거 이력과 비교하는 MVP입니다. AWS 모드에서는 분석 상태·수치·요약을 DynamoDB에, 원본·변환 WAV·상세 JSON을 S3에 저장합니다. GPT 사용 시 `assessment.status`에 참고음 비교의 예비 판정을 표시합니다. `anomalyScore`는 `null`입니다.

## 실행

Windows PowerShell에서 저장소 루트를 기준으로 실행합니다. Python 3.13 환경에서 검증합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-lock.txt
cd backend
Copy-Item .env.example .env
..\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

API 문서: http://127.0.0.1:8000/docs

### EC2에서 재부팅 후 자동 실행

현재 EC2의 `/root/AutoDoctor` 체크아웃을 사용하는 팀 데모 구성입니다. `backend/.env`의 S3·DynamoDB 설정과 인스턴스 역할을 그대로 사용합니다. 서비스는 `127.0.0.1:8000`에서만 요청을 받으므로 PC에서는 기존 SSH 포트 포워딩이 필요합니다. 작업자가 서버 프로세스 안에서 실행되므로 Uvicorn을 별도로 또 켜거나 `--workers`를 추가하지 마세요.

EC2에 저장소의 최신 파일을 가져온 뒤, 실행 중인 수동 Uvicorn 터미널에서 `Ctrl+C`를 누르고 다음을 **EC2 터미널**에서 한 번 실행합니다. 서비스 파일에 비밀값은 없으며 `.env`를 복사하거나 출력하지 않습니다.

```bash
cd /root/AutoDoctor/backend
sudo install -m 0644 infra/auto-doctor-backend.service /etc/systemd/system/auto-doctor-backend.service
sudo systemctl daemon-reload
sudo systemctl enable --now auto-doctor-backend
sudo systemctl is-enabled auto-doctor-backend
sudo systemctl is-active auto-doctor-backend
curl -fsS http://127.0.0.1:8000/health
```

`enabled`, `active`, `{"status":"ok",...}`가 각각 나와야 합니다. 시작에 실패하면 `sudo journalctl -u auto-doctor-backend -n 50 --no-pager`로 원인을 확인하세요. `.env`나 코드를 바꾼 후에는 `sudo systemctl restart auto-doctor-backend`를 실행합니다. 사용하지 않을 때 작업자의 DynamoDB 조회를 멈추려면 `sudo systemctl stop auto-doctor-backend`를 실행하고, 다시 사용할 때는 `sudo systemctl start auto-doctor-backend`를 실행하세요.

현재 체크아웃이 `/root` 아래에 있어 서비스도 `root`로 실행합니다. 추후 배포 위치를 일반 사용자 디렉터리로 옮기고 전용 실행 계정을 사용할 수 있습니다. PC의 웹 서버와 SSH 터널은 이 설정만으로 자동 시작되지 않습니다.

`requirements-lock.txt`는 검증한 Windows/Python 3.13 환경의 버전을 고정합니다. 다른 운영체제에서 새로 의존성을 해결할 때는 `requirements.txt`를 사용하고 테스트를 다시 실행하세요.

기본 설정은 AWS 계정 없이 실행됩니다. 별도 FFmpeg 설치 없이 `imageio-ffmpeg`에 포함된 실행 파일을 사용합니다. 첫 분석 시 librosa/Numba 초기화 때문에 시간이 더 걸릴 수 있습니다.

다른 PowerShell 창에서:

```powershell
cd backend
..\.venv\Scripts\python.exe scripts/demo.py
# 실제 자동차 녹음이 있다면:
..\.venv\Scripts\python.exe scripts/demo.py --file "C:\녹음\engine.m4a" --vehicle-id car-001
# 과거 비교 테스트: 같은 차량과 조건으로 두 번 실행하세요.
..\.venv\Scripts\python.exe scripts/demo.py --vehicle-id comparison-demo --rpm 800 --engine-warm
```

파일을 지정하지 않으면 440Hz 합성 신호로 전체 흐름을 검증합니다. 자동차 진단 데이터나 성능 검증 데이터가 아닙니다.

### 부품별 비교 JSON과 로컬 모의 판정

`backend`에서 분석 대상, 정상·이상 참고음과 정답을 가린 검사음을 지정합니다. JSON에는 세 음원의 측정값과 녹음 조건이 들어갑니다. 파일명과 검사 정답은 평가 기록에 보관합니다. 아래 특징은 예비 비교용으로 계산합니다.

| `--target` | 분석 대상 | 녹음 조건 | 비교 특징 |
| --- | --- | --- | --- |
| `drive_belt_system` | 겉벨트·텐셔너 | 공회전 | 1.5~6kHz 후보 구간의 시작·길이·피크 |
| `starter_motor` | 스타터 모터 | 시동 | 동작음 시작·전환 후보, 전환 전 길이와 맥동 |
| `timing_chain` | 타이밍 체인·텐셔너 | 시동 또는 공회전 | 짧은 타격음 후보 시각과 반복 간격 |
| `ignition_idle` | 점화 계통·불규칙 공회전 | 공회전 | 저주파 맥동 간격과 크기의 변동 |
| `alternator` | 발전기 풀리·베어링 | 공회전 | 고주파 후보 구간과 주파수 대역별 에너지 비율 |

```powershell
New-Item -ItemType Directory -Force data/assessment
..\.venv\Scripts\python.exe -m scripts.prepare_assessment --target starter_motor --normal "C:\녹음\normal.wav" --abnormal "C:\녹음\abnormal.wav" --test "C:\녹음\test_A.wav" --output data/assessment/starter_motor-test-A.json
```

녹음 조건을 알고 있으면 `--contexts`로 조건 JSON을 전달합니다. 세 음원의 키는 `normalReference`, `abnormalReference`, `test`이며, 각 항목에 `vehicleModel`, `location`, `operatingState`, `engineWarm`, `rpm`, `electricalLoad`를 넣을 수 있습니다. 모르는 값은 `null`입니다. 시동과 공회전이 섞인 세트는 비교 요청에서 제외합니다.

브라우저에서 모의 판정을 볼 때는 `--test`를 빼고 참고음 파일을 만들어 대상별로 등록합니다. 파일명은 `starter_motor.json`처럼 대상 코드에 `.json`을 붙입니다. 파일이 이미 있다면 생성 명령을 건너뛰고 환경 변수 설정부터 진행합니다. 참고음이 없거나 시동·공회전 조건이 명시적으로 다르면 화면에 검사음 특징을 표시합니다. `SAMPLE_RATE`를 변경했다면 참고음 생성과 백엔드 실행에 같은 값을 사용합니다.

```powershell
..\.venv\Scripts\python.exe -m scripts.prepare_assessment --target starter_motor --normal "C:\녹음\normal.wav" --abnormal "C:\녹음\abnormal.wav" --output data/assessment/starter_motor.json
$env:STORAGE_MODE = "local"
$env:DATABASE_MODE = "sqlite"
$env:REPORT_MODE = "local"
$env:DATA_DIR = "data/assessment-demo"
$env:ASSESSMENT_MODE = "mock"
$env:ASSESSMENT_REFERENCE_DIR = "data/assessment"
$env:API_KEY = "local-assessment-demo"
..\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8001
```

다른 PowerShell 창에서 저장소 루트로 이동해 프런트엔드를 켭니다. 여기서 `API_KEY`는 두 로컬 프로세스 사이의 시험용 값입니다.

```powershell
$env:API_KEY = "local-assessment-demo"
.\.venv\Scripts\python.exe dev_server.py --port 3001 --backend-port 8001
```

브라우저에서 http://127.0.0.1:3001 을 열고 분석 대상과 녹음 조건을 고른 뒤 검사음을 올립니다. 기본 보고서에 `모의 판정 · 판단 불가`와 대상별 비교 특징이 표시됩니다. 기본 `ASSESSMENT_MODE=off`에서도 분석 대상을 선택하면 검사음의 특징을 볼 수 있습니다.

실제 GPT 판정과 GPT 맞춤 보고서를 쓰려면 백엔드 시작 전에 `ASSESSMENT_MODE=nxtcloud`, `REPORT_MODE=nxtcloud`를 설정합니다. 백엔드의 `.env`에 넥스트클라우드 `LLM_API_KEY`를 저장하고, 데모 프록시와 백엔드에는 동일한 `API_KEY`를 설정합니다. GPT-6.1 Sol은 선택한 대상의 두 참고음과 검사음의 측정값 JSON으로 판정합니다. 맞춤 보고서 호출에는 그 결과와 보고서에 필요한 측정값, 내 차 기준음 비교 결과, 신호등, 운전자 수준을 전달합니다. 두 호출에 원본 WAV 및 검사 파일명은 포함하지 않습니다. AI 문진(`POST /triage`)도 같은 `LLM_API_KEY`로 GPT-6.1 Sol을 호출하며, 키가 없으면 키워드 규칙으로 답합니다.

결과의 `assessment.status`는 `NORMAL_SUSPECTED`, `ABNORMAL_SUSPECTED`, `INSUFFICIENT_DATA` 중 하나입니다. 해당 대상의 참고음이 없거나 시동·공회전 조건이 맞지 않으면 특징을 표시하고 판단을 보류합니다. GPT 호출에 실패해도 분석은 완료되며 `ASSESSMENT_GENERATION_FAILED` 경고를 남깁니다.

### 분석 항목별 참고음 여러 쌍 등록

`ASSESSMENT_REFERENCE_DIR/<분석 항목>/<세트 ID>.json`에 정상·이상 참고음 한 쌍당 JSON 파일 하나를 둡니다. 파일명에서 `.json`을 뺀 값이 결과에 표시할 세트 ID입니다. 영문, 숫자, 밑줄, 하이픈으로 중립적인 ID를 붙입니다.

| 분석 항목 폴더 | 한 세트에 허용되는 녹음 조건 |
| --- | --- |
| `drive_belt_system/` · 겉벨트·텐셔너 | 공회전 |
| `starter_motor/` · 스타터 모터 | 시동 |
| `timing_chain/` · 타이밍 체인·텐셔너 | 시동 세트 또는 공회전 세트 |
| `ignition_idle/` · 점화 계통·불규칙 공회전 | 공회전 |
| `alternator/` · 발전기 풀리·베어링 | 공회전 |

아래는 점화 계통 세트를 생성하는 PowerShell 예입니다. EC2에서 바로 등록할 경우에도 실행 중인 **EC2 분석 작업자**의 `ASSESSMENT_REFERENCE_DIR`가 가리키는 디렉터리 아래에 저장합니다. 브라우저가 올리는 음원용 S3 경로와는 별개입니다.

```powershell
New-Item -ItemType Directory -Force data/assessment/ignition_idle
..\.venv\Scripts\python.exe -m scripts.prepare_assessment --target ignition_idle --normal "C:\녹음\normal.wav" --abnormal "C:\녹음\abnormal.wav" --contexts "C:\녹음\context.json" --output data/assessment/ignition_idle/IDLE-01.json
```

조건 JSON의 `normalReference`와 `abnormalReference` 양쪽에 확인된 `operatingState`를 같은 값으로 적습니다. 공회전은 `IDLE`, 시동은 `STARTUP`입니다. 타이밍 체인도 한 세트 안에서는 두 녹음의 조건을 맞춥니다. 차종, 녹음 위치, 예열 상태, 전기 부하, RPM은 확인한 값만 적습니다. 예를 들어 `{"normalReference":{"operatingState":"IDLE"},"abnormalReference":{"operatingState":"IDLE"}}`는 공회전 외의 조건이 미상인 세트입니다.

작업자를 다시 시작하면 폴더의 세트를 읽습니다. 검사음과 시동·공회전 조건이 같은 세트 중 두 참고음과 일치하는 조건이 많은 순으로 고릅니다. 동률이면 차이가 확인된 조건이 적은 세트, RPM 차이가 작은 세트, 세트 ID 순으로 고릅니다. 두 참고음 모두 검사음과 150rpm 이내이면 RPM 조건이 비슷한 것으로 셉니다. 150rpm은 참고음 선택을 위한 초기 설정값입니다. 결과에는 선택된 ID와 비교 조건을 표시하며 GPT에는 선택된 정상·이상 한 쌍만 보냅니다. 같은 작동 조건의 세트가 없으면 판정을 보류합니다.

항목 폴더가 없거나 비어 있으면 기존 `<분석 항목>.json`을 사용합니다. `ASSESSMENT_REFERENCE_FILE`을 지정한 경우 그 파일의 분석 항목은 해당 파일을 우선합니다. 팀이 정답을 평가하는 검사음은 참고음으로 겸용하지 않습니다.

### 녹음 상황 자동 추정

사용자가 `잘 모르겠어요`를 고르면 시동 전환이나 지속적인 엔진 소리의 단서를 확인합니다. 뚜렷한 시동 패턴은 스타터 모터 참고음과 비교하고, 공회전으로 추정되며 높은 소리가 이어지는 경우에는 겉벨트 참고음과 비교합니다. 어느 쪽인지 구분하거나 공회전에서 비교할 계통을 고르기 어려우면 화면에서 상황을 확인할 수 있습니다. 사용자가 확인하면 선택한 파일로 새 분석을 요청합니다.

자동 추정과 사용자가 입력한 상황은 별도로 기록합니다. 이 기능의 초기 규칙은 시연용 자료와 합성 신호로 검증하며, 판정 성능은 별도 차량의 녹음으로 확인해야 합니다.

### 로컬에서 검사 음원 반복 평가

검사 파일 목록을 JSON 배열로 저장합니다. 아래 예시의 `audio`는 목록 파일을 기준으로 한 상대 경로 또는 절대 경로입니다. `expected`에는 후보 라벨을 적고, 확인되지 않았으면 생략합니다. `context`에는 서비스에서 입력하는 것과 동일한 녹음 조건을 기록합니다.

```json
[
  {
    "id": "BELT-A",
    "audio": "test_A.wav",
    "expected": "NORMAL_SUSPECTED",
    "context": {"targetSystem": "drive_belt_system", "operatingState": "IDLE"}
  }
]
```

`backend` 폴더에서 아래 명령을 실행합니다. `--live`는 로컬 `.env`로 실제 GPT를 판정과 보고서에 호출합니다. 빼면 모델 호출 없이 전처리와 비교 입력을 점검합니다. 실제 배포와 같은 참고음 세트를 쓰려면 `--references`에 그 세트의 디렉터리를 지정합니다. 기본 경로는 `data/assessment`입니다.

```powershell
..\.venv\Scripts\python.exe -X utf8 -m scripts.evaluate_audio data/evaluation/belt-cases.json --live
```

실행마다 새 결과 폴더에 `summary.md`와 `results.json`을 씁니다. 요약에서 후보 라벨 일치·불일치, 모델 판단 불가, GPT 오류, 맞춤 보고서 여부를 봅니다. 상세 JSON에는 측정값과 판정·보고서 데이터가 들어갑니다. 후보 라벨과 검사 파일 경로는 모델 요청에 포함되지 않습니다. 이 평가는 과거 차량 이력 없이 실행합니다.

판정 프롬프트는 `app/assessment.py`, 맞춤 보고서와 문진 프롬프트는 `app/claude_ai.py`에서 바꿉니다. 한 번에 하나를 수정하고 같은 파일로 다시 실행해 이전 결과와 비교합니다. 수정에 사용한 음원의 결과를 개선 기록으로 남기고, 성능 평가는 별도 검사 음원에서 확인합니다.

## 구현한 처리 흐름

1. 업로드 ID와 전송 주소 발급
2. 원본 오디오 저장: 로컬 파일 또는 S3
3. 분석 요청을 선택한 저장소(SQLite 또는 DynamoDB)에 저장하고 HTTP 202 반환
4. 단일 백그라운드 작업자가 FFmpeg로 mono PCM WAV 변환
5. librosa와 scipy로 RMS, 최대 진폭, 주요 주파수, spectral centroid, ZCR, MFCC 평균·표준편차 추출
6. 같은 차량의 과거 이력을 조회하고 Python으로 비교 가능한 기록의 수치 변화 계산
7. 현재 특징·과거 요약·계산한 변화량을 기본 설명 템플릿 또는 Bedrock Converse로 전달
8. JSON 리포트 저장 및 분석 상태 갱신
9. 결과와 차량별 이력 조회

분석은 1~60초, 업로드는 20MiB 이하가 기본입니다. 과도하게 긴 파일은 조용히 잘라 판정하지 않고 실패 처리합니다. 무음·손상 파일도 실패 상태를 반환합니다. 원본과 정규화 WAV를 보존하며 작업용 임시 파일만 삭제합니다. 16kHz는 초기 처리 기준이며 고주파 분석이 필요하면 기준과 모델을 함께 재설계해야 합니다.

## 프론트엔드 연동

현재 로컬 데모 화면은 저장소 루트의 `dev_server.py`를 통해 같은 출처의 `/api/*`로 요청합니다. 이 서버가 PC의 `backend/.env`에서 `API_KEY`를 읽고 백엔드의 `X-API-Key` 헤더로 전달하므로 화면에는 키 입력란이 없습니다. 직접 API를 호출하는 별도 클라이언트는 여전히 `X-API-Key`가 필요합니다. 이 프록시는 로컬 데모용이며 사용자별 인증을 대체하지 않습니다.

| API | 동작 |
| --- | --- |
| `POST /uploads` | 파일명·Content-Type을 받아 업로드 주소 발급 |
| `PUT /uploads/{id}/content` | 로컬 모드에서 원시 파일 바이트 업로드 |
| `POST /analyses` | 분석 요청, `analysisId` 및 `statusUrl` 반환 |
| `GET /analyses/{id}` | 상태·결과·실패 코드 조회 |
| `GET /vehicles/{id}/analyses?limit=20&offset=0` | 차량별 최신순 이력 조회 |
| `GET /vehicles/{id}/analyses/latest` | 가장 최근에 접수된 분석의 상태·상세 결과 조회 |
| `GET /health` | 실행 상태와 활성 모드 확인 |

업로드 생성:

```json
{"filename":"engine.m4a","contentType":"audio/mp4"}
```

응답의 `upload.method`에 따라 업로드합니다. 로컬은 `PUT`으로 파일 바이트를 보내고, S3는 `POST` multipart form에 `upload.fields` 전체와 마지막 `file` 필드를 보냅니다. 로컬은 응답의 `headers`를 사용하세요. S3 주소에 백엔드 API 키를 전송하지 마세요.

분석 요청:

```json
{
  "vehicleId": "car-001",
  "uploadId": "업로드 응답의 UUID",
  "recordingContext": {
    "location": "엔진룸 주변",
    "operatingState": "IDLE",
    "engineWarm": true,
    "rpm": 800
  }
}
```

1~2초 간격으로 `statusUrl`을 조회합니다. `QUEUED → PROCESSING → COMPLETED / FAILED`로 진행됩니다. 동일 업로드·동일 조건을 재요청하면 기존 분석 ID를 반환합니다. 같은 업로드를 다른 차량·조건으로 재사용하면 409입니다. 실패한 작업을 다시 실행하려면 새 업로드를 만드세요.

`COMPLETED`는 오디오 처리 완료를 뜻합니다. 화면에는 `result.assessment.status`와 `result.report.analysisLimitations`를 함께 표시하세요. `NXTCLOUD_GPT`는 게이트웨이 GPT 맞춤 보고서, `CLAUDE`는 Claude API 맞춤 보고서, `LOCAL_TEMPLATE`는 기본 설명, `LOCAL_FALLBACK`은 AI 호출 실패 또는 잘못된 응답으로 기본 설명을 사용한 상태입니다.

주요 실패 코드: `AUDIO_DECODE_FAILED`, `AUDIO_TOO_SHORT`, `AUDIO_TOO_LONG`, `AUDIO_SILENT`, `ANALYSIS_FAILED`, `WORKER_INTERRUPTED`. 서버 내부 오류와 AWS 자격 증명은 API 응답에 노출하지 않습니다.

## 넥스트클라우드 GPT 맞춤 보고서와 AI 문진

운영진이 발급한 모델 키는 서버의 `backend/.env`에 `LLM_API_KEY`로 저장합니다. 카닥터의 업로드 API를 인증하는 `API_KEY`는 기존 값을 사용합니다.

```dotenv
REPORT_MODE=nxtcloud
LLM_API_KEY=발급받은-모델-키
```

백엔드는 `https://bedrock.nxtcloud.kr/v1/chat/completions`의 `bedrock-gpt-6.1-sol`로 Python 음향 특징, 내 차 기준음 비교 결과, 신호등, 운전자 수준을 보내고, 보고서 JSON을 검증합니다. 게이트웨이는 출력 형식을 강제하지 못하므로 지시문에 JSON 스키마를 붙이고 응답을 검증하며, 실패하면 기본 설명으로 대체합니다. 저장소와 DB는 로컬 모드로 시험할 수 있습니다. 백엔드를 재시작한 뒤 새 음원을 분석해 `result.reportProvider`가 `NXTCLOUD_GPT`이고 화면에 **GPT 맞춤 보고서**가 표시되는지 확인합니다.

AI 문진은 FastAPI에서는 `.env`의 `LLM_API_KEY`를, Lambda에서는 환경 변수 `LLM_API_KEY`를 읽습니다. 이 호출은 표준 라이브러리만 쓰므로 Lambda ZIP에 패키지를 더 넣지 않아도 됩니다. 응답에 3~6초가 걸리므로 Lambda 제한 시간은 20초 이상으로 설정합니다. `ANTHROPIC_API_KEY`와 `REPORT_MODE=claude`는 Claude API를 직접 부르는 선택 경로이며, 문진은 `LLM_API_KEY`가 있으면 게이트웨이를 먼저 씁니다.

## AWS 연결

이 구현은 Python 서버에서 실행하며 S3·DynamoDB·Bedrock을 호출할 수 있습니다. DynamoDB 모드에서는 업로드 메타데이터와 작업 상태도 DynamoDB에 저장하며 SQLite를 사용하지 않습니다. 실제 AWS 리소스 생성·배포·계정 연결 검증은 아직 수행하지 않았습니다. 아래 설정과 템플릿은 연결 준비물입니다.

`.env`에서 필요한 기능만 활성화합니다.

```dotenv
STORAGE_MODE=s3
DATABASE_MODE=dynamodb
REPORT_MODE=bedrock
AWS_REGION=ap-northeast-2
S3_BUCKET=실제-비공개-버킷
BEDROCK_MODEL_ID=계정과-리전에서-Converse를-지원하는-모델-ID
DYNAMODB_TABLE=auto-doctor-analyses
DYNAMODB_UPLOADS_TABLE=auto-doctor-uploads
API_KEY=충분히-긴-임의의-데모용-키
```

AWS 인증은 SDK 기본 체인(SSO 프로필, 환경 변수, 실행 역할)을 사용합니다. 키를 소스 코드에 기록하지 마세요. S3 버킷을 공개할 필요는 없습니다. 실행 역할에는 해당 버킷의 `raw/*`에 `s3:PutObject`, `s3:GetObject`, `reports/*`에 `s3:PutObject`, `s3:GetObject`, `processed/*`에 `s3:PutObject`, 선택한 모델에 `bedrock:InvokeModel` 권한이 필요합니다. DynamoDB 두 테이블에는 `GetItem`, `PutItem`, `UpdateItem`, 분석 테이블의 두 인덱스에는 `Query` 권한이 필요합니다. 고객 관리 KMS 또는 추론 프로필을 쓰면 관련 권한을 추가해야 합니다.

`backend/infra/storage-stack.json`은 비공개 S3 버킷, 분석 테이블, 업로드 테이블을 만드는 CloudFormation 템플릿입니다. AWS CLI와 리소스 생성 권한을 갖춘 환경에서 아래 명령으로 배포할 수 있습니다. 리소스는 스택 삭제 후에도 보존되도록 설정했습니다.

```powershell
# backend 폴더에서 실행. 실제 AWS 리소스와 비용이 발생합니다.
aws cloudformation deploy --template-file infra/storage-stack.json --stack-name auto-doctor-storage --region ap-northeast-2
aws cloudformation describe-stacks --stack-name auto-doctor-storage --region ap-northeast-2 --query "Stacks[0].Outputs"
```

출력된 버킷·테이블 이름을 `.env`에 넣고 서버를 재시작하세요. 실행 역할 권한은 별도로 부여해야 합니다. Bedrock을 제외한 저장 경로부터 확인하려면 `REPORT_MODE=local`로 둘 수 있습니다.

### DynamoDB 조회 구조

- 분석 테이블 기본 키: `analysisId`. 기존 `/analyses/{id}` API에서 직접 조회합니다.
- `vehicle-history-index`: PK `vehicleId`, SK `createdAtId` (UTC 생성 시각 + 분석 ID). 차량별 최신순 조회를 지원합니다.
- `status-lease-index`: PK `processingStatus`, SK `leaseUntil`. MVP 작업자가 대기 작업과 만료된 작업을 조회합니다.
- 업로드 테이블 키: `uploadId`. 업로드 ID와 S3 키·형식 매핑을 보관합니다.
- 수치·판정·AI 요약·권장 사항·원본/WAV/리포트 경로·전처리 버전·참고 분석 ID를 저장합니다. MFCC 배열과 전체 비교 결과는 S3 상세 JSON에 저장합니다.
- GSI는 최종적 일관성을 사용하므로 방금 완료한 기록의 목록·비교 반영은 지연될 수 있습니다. 개별 결과는 기본 키를 강한 일관성으로 조회한 뒤 S3 상세 파일을 읽습니다.
- 이력 API의 `result`는 DynamoDB 모드에서 요약입니다. 전체 MFCC·비교 결과는 개별 결과 API를 호출하세요. `offset`은 MVP 호환용이며 최대 1,000입니다. 큰 이력은 커서 페이지네이션으로 전환해야 합니다.

### 과거 이력 비교 규칙

현재 요청보다 먼저 생성된 같은 차량의 최근 50건에서, 완료 상태이고 녹음 위치·시동/공회전 상태·예열 여부·RPM·전기 부하·분석 대상·샘플링 주파수·전처리 버전·모델 버전이 일치하는 최대 3건을 선택합니다. RPM 또는 예열 여부가 없으면 비교하지 않습니다. `HISTORY_CANDIDATES`, `HISTORY_REFERENCES`로 조회·참조 개수를 조절할 수 있습니다.

Python이 RMS·주요 주파수·spectral centroid의 차이와 변화율을 계산합니다. 이전 값이 0이면 변화율은 `null`입니다. `result.comparison.references`에 실제 사용한 분석 ID·시각·계산값·과거 요약을 저장합니다. 과거 요약은 미검증 AI 의견으로 표시하며 정상 기준 또는 확인된 정비 사례로 취급하지 않습니다. Bedrock은 이 자료를 설명하고, 기본 리포트도 과거 비교 여부를 표시합니다.

조건 일치는 마이크·거리·자동 음량 조정까지 통제했다는 뜻이 아닙니다. 수치 변화는 고장·악화 판정이 아닙니다. `NO_COMPARABLE_HISTORY`일 때 추세를 생성하지 않습니다. 이전 버전의 로컬 기록은 전처리 버전 정보가 없으므로 비교 대상에서 제외됩니다. 로컬 데이터를 AWS로 자동 복사하거나 마이그레이션하지는 않습니다.

브라우저에서 S3에 직접 업로드하려면 버킷 CORS에 실제 프론트엔드 origin, POST, Content-Type 허용을 설정해야 합니다. API CORS는 `.env`의 `CORS_ORIGINS`로 별도 설정합니다. 업로드 URL은 15분 유효하고 크기 조건을 포함합니다. 파일의 실제 디코딩 가능 여부는 분석 작업에서 검증합니다.

API 키를 설정했다면 `/health`와 문서를 제외한 요청에 `X-API-Key` 헤더를 넣으세요. Swagger의 Authorize 버튼에서도 입력할 수 있습니다. 데모 스크립트를 사용할 때는 PowerShell 환경 변수에도 `$env:API_KEY="..."`를 설정하세요.

## 실행 범위와 다음 단계

- 현재 API 키는 팀 데모용 공유 키입니다. 사용자별 소유권·인증이 없으므로 공개 서비스로 노출하지 마세요. 로컬 기본 바인딩은 127.0.0.1입니다.
- SQLite 모드는 **서버 프로세스 1개**를 전제로 합니다. `--workers`를 늘리지 마세요. 실행 중 재시작된 작업은 `WORKER_INTERRUPTED`, 대기 작업은 재시작 후 처리합니다.
- DynamoDB 작업자는 조건부 갱신으로 작업을 선점합니다. 선점 유효시간은 15분이고, 중단된 작업은 유효시간이 지난 후 `WORKER_INTERRUPTED`로 처리합니다. 자동 재분석은 하지 않습니다. 3초마다 상태 인덱스를 조회하는 MVP 구현이므로 유휴 상태에도 요청 비용이 발생합니다. 대규모 운영용 큐는 아닙니다.
- S3 presigned POST는 만료 전 재사용할 수 있습니다. 운영 환경에서는 버전 관리와 버전 고정 또는 확정 파일 복사를 도입해야 합니다.
- 운영 확장 시 상태 인덱스 폴링을 SQS 작업 큐로 바꾸고 별도 분석 작업자·재시도·DLQ를 구현합니다. 현재 프로세스 내부 작업자를 Lambda HTTP 핸들러로 그대로 옮기면 안 됩니다.
- 차량 등록 API·사용자별 인증 및 소유권·정비 이력·정상 기준 모델·스펙트로그램·추세/삭제 API는 다음 단계입니다. 현재는 팀 데모용이며 `vehicleId`로 분석 이력을 구분합니다. 요청에 임의의 `userId`를 넣어 인증된 것처럼 처리하지 않습니다.
- 초기 데이터 수집은 동일 차량, 동일 녹음 위치, 공회전, RPM·예열 여부를 기록하는 방식으로 진행하세요. 이상 탐지 모델과 임계값은 학습 데이터와 분리된 검증 데이터로 평가한 뒤 연결합니다.

## 테스트

```powershell
cd backend
..\.venv\Scripts\python.exe -m pip install -r requirements-dev-lock.txt
..\.venv\Scripts\python.exe -m pytest -q
```

실제 FFmpeg 변환·주파수 추출·결과 저장·중복 요청·오류 상태·API 키·크기 제한·재시작 복구를 검사합니다. Moto의 모의 S3/DynamoDB에서 두 번의 분석 → 과거 이력 조회 → 수치 비교 → 새 보고서 저장까지 검증합니다. 조건 불일치·0 나눗셈·작업 선점·만료도 검사합니다. Bedrock은 모의 응답으로 검사하므로 클라우드 비용이 발생하지 않습니다.

## 참고 문서

- [FastAPI 백그라운드 작업과 실행 범위](https://fastapi.tiangolo.com/tutorial/background-tasks/)
- [Boto3 Bedrock Converse](https://docs.aws.amazon.com/boto3/latest/reference/services/bedrock-runtime/client/converse.html)
- [S3 presigned URL](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html)
- [librosa MFCC](https://librosa.org/doc/main/api/generated/librosa.feature.mfcc.html)
