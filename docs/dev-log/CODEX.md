# Codex 개발 기록

Codex는 이 저장소의 `AGENTS.md`에 따라 주요 기능 구현이나 오류 해결을 마친 뒤 [Notion 개발 페이지](https://app.notion.com/p/42979792fb098075ae02e7fe43a7fe93)에 날짜별 기록을 추가합니다. Kiro의 로컬 기록은 `.kiro/steering/dev-log.md`와 `.kiro/hooks/dev-log.json`이 담당합니다.

Codex 기록은 저장소에서 실행한 작업과 연결된 Notion 도구가 있는 세션에 적용됩니다. Git 커밋을 감시하는 백그라운드 서비스나 예약 작업은 아닙니다. Notion 연결이 없는 세션에서는 자동 게시가 되지 않으며, Codex가 그 사실을 보고해야 합니다.
