# AutoDoctor

자동차 소리 업로드 화면과 백엔드 처리 파이프라인을 함께 관리하는 프로젝트입니다. 프론트엔드는 `dist/`, Python 백엔드는 `backend/`에 있습니다.

## 현재 기능

- WAV, MP3, M4A 파일 선택 및 드래그 앤 드롭
- 파일당 최대 200MB, 브라우저 오디오 재생
- 로딩 표시, 취소, 예시 결과, 새 파일 선택
- 모바일 대응 및 흰색·검은색·회색 UI

현재는 진단 모델과 서버가 연결되지 않았습니다. 파일은 서버에 업로드되지 않으며, 모든 파일에 같은 예시 결과를 표시합니다. M4A 재생 가능 여부는 브라우저와 파일 코덱에 따라 다릅니다.

## 실행

별도 패키지 설치 없이 Python 3로 정적 서버를 실행할 수 있습니다.

```sh
python -m http.server 3000 --directory dist
```

브라우저에서 http://localhost:3000 에 접속합니다. 백엔드는 별도 프로세스로 8000번 포트에서 실행합니다.

## 백엔드 파이프라인

소리 업로드 → 원본 저장 → 전처리 → 분석 모듈 → 과거 이력 조회 → 보고서 생성·저장 → 결과 조회 흐름을 구성했습니다. 실제 차량 고장 진단과 정확도 검증은 후속 작업입니다.

- 로컬 모드: 파일 저장 + SQLite + 기본 보고서로 AWS 없이 실행
- AWS 연결 코드: S3 파일 저장, DynamoDB 상태·차량별 이력, Bedrock 보고서 생성
- 개발용 음향 특징 추출과 과거 수치 비교 구현 포함. 정상·고장 판정 모델은 없으며 `INSUFFICIENT_DATA`를 반환
- AWS 실배포와 프론트엔드 API 연결은 아직 수행하지 않음

Windows PowerShell에서 저장소 루트 기준:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-lock.txt
cd backend
Copy-Item .env.example .env
..\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

API 문서는 http://127.0.0.1:8000/docs 에서 확인합니다. API 규격·AWS 설정·테스트 방법은 [백엔드 안내](backend/README.md)를 참고하세요. 프론트엔드의 200MB 제한과 백엔드 기본 20MiB 제한은 API 연결 시 통일해야 합니다.

## 테스트

Node.js 18 이상에서 실행합니다.

```sh
node --test tests/upload.test.cjs
node --check dist/app.js
```

파일 선택과 크기 제한, 화면 전환 및 오류 처리를 검증하는 단위 테스트입니다. 실제 오디오 디코딩과 모델 진단 정확도는 검증하지 않습니다.

## 파일 구성

```text
dist/index.html        페이지 구조
dist/style.css         스타일
dist/app.js            파일 선택과 화면 전환
tests/upload.test.cjs  업로드 흐름 테스트
backend/app/          백엔드 API·처리 파이프라인
backend/tests/        로컬 및 모의 AWS 테스트
backend/infra/        S3·DynamoDB 배포 템플릿
```

정적 호스팅 시 배포 디렉터리를 `dist`로 설정하면 됩니다. 백엔드는 별도 Python 서버가 필요합니다. `.env`, AWS 자격 증명, 녹음 파일, 로컬 DB, 가상환경은 저장소에 포함하지 않습니다.
