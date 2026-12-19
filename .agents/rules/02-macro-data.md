\---

trigger: model\_decision

description: "PDF 슬라이드 변환, macro\_history.json 누적 저장, 12종 거시경제 지표 및 급변·결측 처리 시 적용"

\---



\# 거시 지표 및 데이터 처리 규칙



1\. 추적 지표 12종: US10Y, US2Y, DXY, USDKRW, VIX, MOVE, WTI, 금(GOLD), 구리(COPPER), S\&P 500(SPX), 나스닥(NASDAQ), 코스피(KOSPI).

2\. 비파괴 누적 원칙: data/macro\_history.json 은 기존 records 를 삭제·덮어쓰지 않고 신규 날짜만 추가한다. 저장 시 임시 파일에 먼저 쓴 뒤 os.replace() 로 원자적 교체한다.

3\. 중복 방지: inbox/ 의 PDF는 SHA-256 해시를 계산해 processed\_hashes 에 이미 있으면 변환을 건너뛴다.

4\. 슬라이드 출력 경로: archive/YYYY-MM-DD/slides/slide\_01.png (01, 02 두 자리 순번, pypdfium2 + Pillow 사용).

5\. 결측·급변 예외: 휴장이나 누락 값은 null 로 명시하고 0으로 채우지 않는다. 그룹별(금리/환율/변동성/원자재/지수) 차등 급변 임계치 초과 시 별도 flag 필드로 표시하되 임의 보정하지 않는다.

