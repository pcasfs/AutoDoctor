# AutoDoctor

자동차 소리 업로드 화면과 백엔드 처리 파이프라인을 함께 관리하는 프로젝트입니다. 프론트엔드는 `dist/`, Python 백엔드는 `backend/`에 있습니다.

## 현재 기능

- WAV, MP3, M4A 음원과 MP4 영상 업로드 및 드래그 앤 드롭. MP4는 소리 트랙을 추출해 분석합니다.
- 파일당 최대 20MiB, 브라우저 오디오 재생
- 백엔드 `/uploads` → S3 presigned POST 또는 로컬 PUT → `/analyses` → 상태 조회 → 보고서·차량 이력 조회
- 로딩 표시, 화면에서 요청 취소, 실제 API 응답 표시, 새 파일 선택
- 모바일 대응 및 흰색·검은색·회색 UI

현재 백엔드에는 검증된 차량 진단 모델이 없습니다. 결과 화면에는 추출된 음향 특징과 `INSUFFICIENT_DATA` 보고서를 표시하며 정상·이상 판정이나 고장 부위를 추정하지 않습니다. M4A 재생 가능 여부는 브라우저와 파일 코덱에 따라 다릅니다.

## 실행

PC의 `backend/.env`에 EC2 백엔드와 같은 `API_KEY`를 설정하고, 백엔드 의존성이 설치된 가상환경에서 데모 서버를 실행합니다. 비밀값을 화면이나 명령줄에 입력하지 않습니다.

```powershell
.\.venv\Scripts\python.exe dev_server.py
```

브라우저에서 http://127.0.0.1:3000 에 접속합니다. 화면에는 차량 ID와 녹음 조건만 입력합니다. `dev_server.py`는 `dist/`를 제공하면서 `/api/*` 요청을 로컬 8000번 포트로 전달하고, PC의 `.env`에서 읽은 키를 서버 쪽에서만 붙입니다. S3 파일 업로드는 백엔드가 발급한 임시 주소로 브라우저가 직접 보냅니다. 기존 `python -m http.server`는 `/api/*` 프록시가 없으므로 분석 화면 실행에 사용하지 않습니다.

EC2 백엔드는 `systemd`로 실행되며 로컬 컴퓨터에서 SSH 포트 포워딩으로 `127.0.0.1:8000`을 연결해야 합니다. 브라우저와 API 프록시는 같은 출처이므로 브라우저의 백엔드 CORS 설정은 필요하지 않지만, S3 직접 업로드를 위해 버킷 CORS의 `AllowedOrigins`에 `http://127.0.0.1:3000`이 있어야 합니다. EC2에서 실행한 `scripts/demo.py` 성공은 브라우저의 S3 업로드 성공을 의미하지 않습니다.

이 방식은 PC에서만 접속하는 팀 데모용입니다. 키를 브라우저에서 숨겨도 사용자 인증이 생기는 것은 아닙니다. 공개 배포 전에는 사용자별 인증·권한 확인과 요청 제한을 설계하고, 서버 쪽 API 경로를 제공해야 합니다. API 키를 반환하는 엔드포인트나 정적 JavaScript에 키를 넣지 마세요.

## 백엔드 파이프라인

소리 업로드 → 원본 저장 → 전처리 → 분석 모듈 → 과거 이력 조회 → 보고서 생성·저장 → 결과 조회 흐름을 구성했습니다. 실제 차량 고장 진단과 정확도 검증은 후속 작업입니다.

- 로컬 모드: 파일 저장 + SQLite + 기본 보고서로 AWS 없이 실행
- AWS 연결 코드: S3 파일 저장, DynamoDB 상태·차량별 이력, Bedrock 보고서 생성
- 개발용 음향 특징 추출과 과거 수치 비교 구현 포함. 정상·고장 판정 모델은 없으며 `INSUFFICIENT_DATA`를 반환
- 프론트엔드 API 호출 코드는 연결됨. 실제 EC2·S3를 거친 브라우저 통합 시연은 별도 검증 필요

Windows PowerShell에서 저장소 루트 기준:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-lock.txt
cd backend
Copy-Item .env.example .env
..\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

API 문서는 http://127.0.0.1:8000/docs 에서 확인합니다. API 규격·AWS 설정·테스트 방법은 [백엔드 안내](backend/README.md)를 참고하세요. 프론트엔드와 백엔드의 기본 업로드 제한은 모두 20MiB입니다.

## 테스트

Node.js 18 이상에서 실행합니다.

```sh
node --test tests/upload.test.cjs
node --check dist/app.js
./.venv/Scripts/python.exe -m unittest discover -s tests -p test_dev_server.py
```

모의 API 응답으로 S3 POST·로컬 PUT 업로드, 분석 결과·이력 표시, 크기 제한과 오류 처리를 검증합니다. 프록시 테스트는 브라우저 응답에 키가 없는지와 백엔드 요청에만 키가 붙는지 확인합니다. 실제 EC2·S3 브라우저 연결, 오디오 디코딩과 모델 진단 정확도는 별도 검증이 필요합니다.

## 파일 구성

```text
dist/index.html        페이지 구조
dist/style.css         스타일
dist/app.js            파일 선택과 API 연결
dev_server.py          로컬 데모 웹 서버·API 프록시
tests/upload.test.cjs  업로드 흐름 테스트
tests/test_dev_server.py  API 키 경계 테스트
backend/app/          백엔드 API·처리 파이프라인
backend/tests/        로컬 및 모의 AWS 테스트
backend/infra/        S3·DynamoDB 배포 템플릿
```

`dist`를 정적 호스팅만 하면 `/api/*`를 처리할 서버가 없으므로 분석 기능이 동작하지 않습니다. 공개 배포에는 인증된 서버 API 경로가 필요합니다. `.env`, AWS 자격 증명, 녹음 파일, 로컬 DB, 가상환경은 저장소에 포함하지 않습니다.
