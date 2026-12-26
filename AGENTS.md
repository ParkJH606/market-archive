# MarketArchive 에이전트 지침

세부 구현 규칙은 `.agents/rules/`를 따른다. 모든 경로는 프로젝트 루트 기준 상대경로만 사용한다.

## 핵심 경로
- 대시보드(작업): `dashboard/current/index.html`
- 대시보드(잠금 기준선, 수정 금지): `dashboard/v0.1/index.html`
- PDF 변환 스크립트: `scripts/pdf_to_slides.py`
- 일일 실행 배치: `scripts/daily_run.bat`
- 슬라이드 출력: `archive/YYYY-MM-DD/slides/`
- 거시 지표 누적 데이터: `data/macro_history.json`
- PDF 입력 대기함: `inbox/`

## 10대 지표 검증 기준
- 대상 지표: `US10Y`, `DXY`, `WTI`, `GOLD`, `SPX`, `HYG`, `BTC`, `VIX`, `FEAR_GREED`, `MOVE`
- 기준 시각: KST 06:00 스냅샷 기준 일별 1회 누적
- 결측 체크: 휴장·수집 누락 값은 `null`로 기록하며 `0` 또는 추정값으로 채우지 않는다.
- 기존 `records`는 삭제·덮어쓰기하지 않고 비파괴 누적 후 `os.replace()`로 원자적 교체한다.

## 모델 라우팅
- 설계·아키텍처·원인분석·장애 트리아지: High 모델 사용
- 경로 정리·인코딩 점검·단순 수정·문서 갱신: Medium 또는 저비용 모델 위임

## 안전규칙
- **No Runaway Refactor**: 요청 범위 외 코드·데이터 구조(`dashboard/v0.1/`, `data/macro_history.json` 원본 스키마)를 임의로 전면 재작성하지 않는다.
- **비파괴 백업**: `dashboard/current/`, `scripts/`, `config/` 수정 전 `scripts/make_snapshot.py` 실행 또는 비파괴 백업을 선행한다.
- **외부 상태 변경 전 승인**: 파일 삭제, 덮어쓰기, 외부 패키지 설치, `git commit`/`push`, 외부 API·원격 상태 변경 전 변경 대상과 이유를 보고하고 승인을 받는다.
