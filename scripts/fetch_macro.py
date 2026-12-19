#!/usr/bin/env python3
"""매일 KST 오전 6시 기준 12종 매크로 지표를 1회 고정 적재하는 스크립트.

- 설정 파일: C:\\MarketArchive\\config\\indicators.json
- 저장 파일: C:\\MarketArchive\\data\\macro_history.json (UTF-8 BOM 없음, 원자적 저장)
- 로그 파일: C:\\MarketArchive\\logs\\macro_fetch.log
- 외부 의존성: yfinance (미설치 시 임의 설치하지 않고 설치 명령만 안내)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# KST(UTC+9) 고정 오프셋
KST = timezone(timedelta(hours=9))

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = PROJECT_ROOT / "config" / "indicators.json"
DATA_FILE = PROJECT_ROOT / "data" / "macro_history.json"
LOG_FILE = PROJECT_ROOT / "logs" / "macro_fetch.log"

INSTALL_HINT = r".\.venv\Scripts\python.exe -m pip install yfinance"
LOOKBACK_DAYS = 20


def log_message(level: str, message: str) -> None:
    """logs\\macro_fetch.log와 표준 출력에 한국어 로그를 기록한다."""
    timestamp = datetime.now(tz=KST).strftime("%Y-%m-%d %H:%M:%S")
    line = f"{timestamp} [{level}] {message}"
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as exc:
        print(f"{timestamp} [오류] 로그 파일 기록 실패 ({LOG_FILE}): {exc}", file=sys.stderr, flush=True)


def load_indicators_config(config_path: Path = CONFIG_FILE) -> list[dict[str, Any]]:
    """config\\indicators.json에서 12종 지표 설정을 읽는다."""
    raw = json.loads(config_path.read_text(encoding="utf-8-sig"))
    indicators = raw.get("indicators")
    if not isinstance(indicators, list) or not indicators:
        raise ValueError(f"지표 설정 배열이 비어 있거나 올바르지 않습니다: {config_path}")
    return indicators


def load_history(data_path: Path = DATA_FILE) -> dict[str, Any]:
    """기존 macro_history.json을 읽는다(UTF-8 BOM 허용)."""
    data = json.loads(data_path.read_text(encoding="utf-8-sig"))
    if not isinstance(data.get("records"), list):
        data["records"] = []
    if not isinstance(data.get("indicators"), list):
        data["indicators"] = []
    if not isinstance(data.get("processed_hashes"), dict):
        data["processed_hashes"] = {}
    return data


def save_history_atomic(data: dict[str, Any], data_path: Path = DATA_FILE) -> None:
    """임시 파일에 먼저 쓴 뒤 os.replace()로 UTF-8(BOM 없음) 원자적 교체 저장한다."""
    data_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = data_path.with_suffix(".json.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp_path.write_text(payload, encoding="utf-8")
    os.replace(tmp_path, data_path)


def validate_date_str(date_str: str) -> str:
    """YYYY-MM-DD 형식 날짜를 검증해 반환한다."""
    datetime.strptime(date_str, "%Y-%m-%d")
    return date_str


def evaluate_signal(
    spec: dict[str, Any],
    latest_val: float | None,
    prev_val: float | None,
) -> tuple[str, float | None]:
    """직전 확정치와 전일 종가를 비교해 상태 플래그와 변동폭을 반환한다.

    반환값: (status_flag, change_value)
    - status_flag: "정상" | "급변" | "휴장확인" | "결측"
    - change_value: 국채 금리는 %p(절대차), 그 외는 % 변동률
    """
    if latest_val is None or not math.isfinite(latest_val):
        return "결측", None

    if prev_val is None or not math.isfinite(prev_val):
        return "정상", None

    # 휴장 또는 갱신 정체로 직전 종가와 완전히 동일한 경우 임의 보정 없이 표시
    if math.isclose(latest_val, prev_val, rel_tol=0.0, abs_tol=1e-12):
        return "휴장확인", 0.0

    threshold_type = spec.get("threshold_type", "pct")
    threshold = float(spec.get("spike_threshold", 3.0))

    if threshold_type == "abs_pp":
        diff_pp = round(latest_val - prev_val, 4)
        if abs(diff_pp) >= threshold:
            return "급변", diff_pp
        return "정상", diff_pp

    if prev_val == 0:
        return "결측", None
    pct_change = round(((latest_val - prev_val) / prev_val) * 100.0, 2)
    if abs(pct_change) >= threshold:
        return "급변", pct_change
    return "정상", pct_change


def fetch_indicator_history(yf_mod: Any, spec: dict[str, Any], target_date: str) -> dict[str, Any]:
    """단일 지표의 직전 마감 종가 및 전일 종가를 조회한다."""
    code = spec["code"]
    ticker = spec["ticker"]
    decimals = int(spec.get("decimals", 2))

    end_dt = datetime.strptime(target_date, "%Y-%m-%d") + timedelta(days=1)
    start_dt = end_dt - timedelta(days=LOOKBACK_DAYS)

    try:
        hist = yf_mod.Ticker(ticker).history(
            start=start_dt.strftime("%Y-%m-%d"),
            end=end_dt.strftime("%Y-%m-%d"),
            interval="1d",
            auto_adjust=False,
        )
    except Exception as exc:
        log_message("오류", f"{code}({ticker}) 수집 실패: {type(exc).__name__}: {exc}")
        return {"value": None, "status": "결측", "change": None, "as_of_date": None}

    if hist is None or getattr(hist, "empty", True) or "Close" not in hist.columns:
        log_message("경고", f"{code}({ticker}) 데이터 비어 있음 -> 결측 처리")
        return {"value": None, "status": "결측", "change": None, "as_of_date": None}

    closes: list[tuple[str, float]] = []
    for idx, val in hist["Close"].items():
        if val is None:
            continue
        try:
            fval = float(val)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(fval):
            continue
        row_date = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
        if row_date <= target_date:
            closes.append((row_date, fval))

    if not closes:
        log_message("경고", f"{code}({ticker}) 기준일({target_date}) 이하 유효 종가 없음 -> 결측 처리")
        return {"value": None, "status": "결측", "change": None, "as_of_date": None}

    latest_date, raw_latest = closes[-1]
    latest_val = round(raw_latest, decimals)
    prev_val = round(closes[-2][1], decimals) if len(closes) >= 2 else None

    status, change = evaluate_signal(spec, latest_val, prev_val)
    if status == "휴장확인":
        log_message("경고", f"{code}({ticker}) 전일 대비 동일값({latest_val}, 기준일={latest_date}) -> 휴장확인")
    elif status == "급변":
        unit = "%p" if spec.get("threshold_type") == "abs_pp" else "%"
        log_message("경고", f"{code}({ticker}) 급변 감지: {latest_val} ({change:+}{unit}, 기준일={latest_date})")

    return {
        "value": latest_val,
        "status": status,
        "change": change,
        "as_of_date": latest_date,
    }


def load_yfinance() -> Any | None:
    """yfinance를 불러오며, 미설치 시 임의 설치하지 않고 명령만 안내한다."""
    try:
        import yfinance  # type: ignore
    except ImportError:
        log_message(
            "오류",
            f"yfinance가 설치되어 있지 않습니다. 아래 명령으로 수동 설치 후 다시 실행하세요: {INSTALL_HINT}",
        )
        return None
    return yfinance


def merge_record(
    data: dict[str, Any],
    specs: list[dict[str, Any]],
    target_date: str,
    snapshot_at: str,
    fetched: dict[str, dict[str, Any]],
    backfill_missing: bool,
) -> tuple[str, int, int, int]:
    """수집 결과를 macro_history 구조에 비파괴로 병합한다.

    반환값: (action_summary, filled_count, skipped_count, missing_count)
    """
    indicator_codes = [s["code"] for s in specs]
    # 현재 활성 12종 지표 목록을 config 기준으로 유지 (과거 레코드의 기존 키는 보존)
    data["indicators"] = indicator_codes

    as_of_candidates = sorted(
        info["as_of_date"] for info in fetched.values() if info.get("as_of_date")
    )
    record_as_of = as_of_candidates[-1] if as_of_candidates else None

    existing = next((r for r in data["records"] if r.get("date") == target_date), None)

    filled = 0
    skipped = 0
    missing = 0

    if existing is None:
        metrics: dict[str, float | None] = {}
        status_flags: dict[str, str] = {}
        flags: dict[str, str] = {}
        changes: dict[str, float | None] = {}
        as_of_dates: dict[str, str | None] = {}

        for code in indicator_codes:
            info = fetched[code]
            metrics[code] = info["value"]
            status_flags[code] = info["status"]
            changes[code] = info["change"]
            as_of_dates[code] = info["as_of_date"]
            if info["status"] == "결측":
                flags[code] = "결측"
                missing += 1
            elif info["status"] in ("급변", "휴장확인"):
                flags[code] = info["status"]
                filled += 1
            else:
                filled += 1

        data["records"].append({
            "date": target_date,
            "as_of_date": record_as_of,
            "snapshot_at": snapshot_at,
            "metrics": metrics,
            "status_flags": status_flags,
            "flags": flags,
            "changes": changes,
            "as_of_dates": as_of_dates,
        })
        return "신규 추가", filled, skipped, missing

    # 기존 레코드가 있는 경우: 비파괴 보호 (확정값 덮어쓰기 금지)
    if not backfill_missing:
        skipped = len(indicator_codes)
        return "스킵(기존 날짜 존재, --backfill-missing 미지정)", filled, skipped, missing

    metrics = existing.setdefault("metrics", {})
    status_flags = existing.setdefault("status_flags", {})
    flags = existing.setdefault("flags", {})
    changes = existing.setdefault("changes", {})
    as_of_dates = existing.setdefault("as_of_dates", {})

    for code in indicator_codes:
        cur_val = metrics.get(code)
        cur_status = status_flags.get(code)
        is_confirmed = cur_val is not None and cur_status in ("정상", "주의", "급변", "휴장확인")
        if cur_val is not None and (is_confirmed or cur_status is None):
            skipped += 1
            continue

        # 기존 값이 null(결측)인 슬롯만 보충
        info = fetched[code]
        if info["value"] is None:
            metrics[code] = None
            status_flags[code] = "결측"
            flags[code] = "결측"
            as_of_dates[code] = None
            changes[code] = None
            missing += 1
        else:
            metrics[code] = info["value"]
            status_flags[code] = info["status"]
            changes[code] = info["change"]
            as_of_dates[code] = info["as_of_date"]
            if info["status"] in ("급변", "휴장확인"):
                flags[code] = info["status"]
            else:
                flags.pop(code, None)
            filled += 1

    if filled > 0:
        existing["snapshot_at"] = snapshot_at
        if record_as_of and not existing.get("as_of_date"):
            existing["as_of_date"] = record_as_of
    return "결측 보충(--backfill-missing)", filled, skipped, missing


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="매일 KST 오전 6시 기준 12종 매크로 지표를 1회 고정 적재합니다."
    )
    parser.add_argument(
        "--date",
        default=None,
        help="저장 기준 날짜 YYYY-MM-DD (기본값: 현재 KST 날짜)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="macro_history.json을 수정하지 않고 수집·판정 결과만 출력합니다.",
    )
    parser.add_argument(
        "--backfill-missing",
        action="store_true",
        help="동일 date에 이미 존재하는 레코드의 null(결측) 슬롯만 보충합니다.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    now_kst = datetime.now(tz=KST)
    snapshot_at = now_kst.strftime("%Y-%m-%d %H:%M:%S KST")

    try:
        target_date = validate_date_str(args.date) if args.date else now_kst.strftime("%Y-%m-%d")
    except ValueError:
        log_message("오류", f"--date 형식이 올바르지 않습니다(YYYY-MM-DD 필요): {args.date}")
        return 1

    try:
        specs = load_indicators_config()
    except Exception as exc:
        log_message("오류", f"설정 파일 로드 실패 ({CONFIG_FILE}): {type(exc).__name__}: {exc}")
        return 1

    yf_mod = load_yfinance()
    if yf_mod is None:
        return 1

    try:
        data = load_history()
    except Exception as exc:
        log_message("오류", f"데이터 파일 로드 실패 ({DATA_FILE}): {type(exc).__name__}: {exc}")
        return 1

    existing = next((r for r in data["records"] if r.get("date") == target_date), None)
    if existing is not None and not args.backfill_missing and not args.dry_run:
        log_message(
            "스킵",
            f"이미 {target_date} 레코드가 존재합니다. 확정값 보호를 위해 덮어쓰지 않습니다 "
            f"(결측 슬롯만 보충하려면 --backfill-missing 사용).",
        )
        return 0

    log_message(
        "정보",
        f"매크로 수집 시작: date={target_date}, snapshot_at={snapshot_at}, "
        f"dry_run={args.dry_run}, backfill_missing={args.backfill_missing}, 종목수={len(specs)}",
    )

    fetched: dict[str, dict[str, Any]] = {}
    for spec in specs:
        fetched[spec["code"]] = fetch_indicator_history(yf_mod, spec, target_date)

    action, filled, skipped, missing = merge_record(
        data=data,
        specs=specs,
        target_date=target_date,
        snapshot_at=snapshot_at,
        fetched=fetched,
        backfill_missing=args.backfill_missing,
    )

    if args.dry_run:
        preview_record = next((r for r in data["records"] if r.get("date") == target_date), None)
        log_message(
            "정보",
            f"[DRY-RUN] 저장 생략 ({action}): 반영예정={filled}, 스킵={skipped}, 결측={missing}",
        )
        print(json.dumps(preview_record, ensure_ascii=False, indent=2))
        return 0

    if action.startswith("스킵"):
        log_message("스킵", f"{action}: date={target_date}")
        return 0

    try:
        save_history_atomic(data)
    except OSError as exc:
        log_message("오류", f"데이터 파일 저장 실패 ({DATA_FILE}): {type(exc).__name__}: {exc}")
        return 1

    log_message(
        "정보",
        f"적재 완료 ({action}): date={target_date}, 반영={filled}, 스킵={skipped}, 결측={missing}",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
