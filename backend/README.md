# 자동차 소리 점검 백엔드

자동차 공회전 소리를 업로드하고, 실제 음향 특징을 추출한 뒤 같은 차량의 과거 이력과 비교하는 MVP입니다. AWS 모드에서는 분석 상태·수치·요약을 DynamoDB에, 원본·변환 WAV·상세 JSON을 S3에 저장합니다. 정상 기준 데이터와 학습 모델은 아직 없으므로 차량의 정상·고장 여부를 판정하지 않습니다. `assessment.status`는 항상 `INSUFFICIENT_DATA`, `anomalyScore`는 `null`입니다.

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

`COMPLETED`는 오디오 처리 완료이며 정상 차량 판정이 아닙니다. 화면에는 `result.assessment.status`와 `result.report.analysisLimitations`를 함께 표시하세요. `LOCAL_TEMPLATE`는 생성형 AI를 호출하지 않은 기본 설명이고, `LOCAL_FALLBACK`은 Bedrock 실패 또는 잘못된 JSON 응답 때문에 기본 설명으로 대체했다는 뜻입니다.

주요 실패 코드: `AUDIO_DECODE_FAILED`, `AUDIO_TOO_SHORT`, `AUDIO_TOO_LONG`, `AUDIO_SILENT`, `ANALYSIS_FAILED`, `WORKER_INTERRUPTED`. 서버 내부 오류와 AWS 자격 증명은 API 응답에 노출하지 않습니다.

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

현재 요청보다 먼저 생성된 같은 차량의 최근 50건에서, 완료 상태이고 녹음 위치·공회전 상태·예열 여부·RPM·샘플링 주파수·전처리 버전·모델 버전이 일치하는 최대 3건을 선택합니다. RPM 또는 예열 여부가 없으면 비교하지 않습니다. `HISTORY_CANDIDATES`, `HISTORY_REFERENCES`로 조회·참조 개수를 조절할 수 있습니다.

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
