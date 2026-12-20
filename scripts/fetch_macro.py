#!/usr/bin/env python3
"""KST 브리핑 날짜 기준 10종 거시 지표를 수집·정합 적재하고 Google Sheets(SSOT)와 연동하는 스크립트.

- 지표 10종:
  - 길목지표(6종): us10y(^TNX), dxy(DX-Y.NYB), wti(CL=F), gold(GC=F), spx(^GSPC), hyg(HYG)
  - 추가지표(4종): btc(BTC-USD), vix(^VIX), fear_greed(CNN), move(^MOVE)
- 설정 파일: C:\\MarketArchive\\config\\indicators.json
- 저장 파일: C:\\MarketArchive\\data\\macro_history.json (최근 90일), data\\macro_10y.json, data\\macro_10y.csv
- 로그 파일: C:\\MarketArchive\\logs\\macro_fetch.log
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# KST(UTC+9) 고정 오프셋
KST = timezone(timedelta(hours=9))

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = PROJECT_ROOT / "config" / "indicators.json"
DATA_FILE = PROJECT_ROOT / "data" / "macro_history.json"
DATA_10Y_FILE = PROJECT_ROOT / "data" / "macro_10y.json"
CSV_10Y_FILE = PROJECT_ROOT / "data" / "macro_10y.csv"
MANIFEST_FILE = PROJECT_ROOT / "data" / "slides_manifest.json"
LOG_FILE = PROJECT_ROOT / "logs" / "macro_fetch.log"

INSTALL_HINT = r".\.venv\Scripts\python.exe -m pip install yfinance"
SHEETS_INSTALL_HINT = r"python -m pip install gspread google-auth"
CNN_FEAR_GREED_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"

LOOKBACK_DAYS = 20
AUTO_BACKFILL_DAYS = 30
BACKFILL_10Y_DAYS = 3652  # 윤년 포함 약 10년
HISTORY_EXPORT_DAYS = 90
DATE_KEY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Google Sheets macro_10y 탭 고정 헤더 (A~O열, 15열)
SHEET_TAB_MACRO = "macro_10y"
SHEET_TAB_EVENTS = "events_note"
SHEET_METRIC_COLS = [
    "us10y",
    "dxy",
    "wti",
    "gold",
    "spx",
    "hyg",
    "btc",
    "vix",
    "fear_greed",
    "move",
]
SHEET_HEADERS_MACRO = [
    "date",
    *SHEET_METRIC_COLS,
    "close_date_us",
    "is_ffill",
    "source",
    "updated_at",
]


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


def is_valid_number(val: Any) -> bool:
    """bool이 아닌 유한 숫자인지 판별한다."""
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def load_indicators_config(config_path: Path = CONFIG_FILE) -> list[dict[str, Any]]:
    """config\\indicators.json에서 10종 지표 설정을 읽는다."""
    raw = json.loads(config_path.read_text(encoding="utf-8-sig"))
    indicators = raw.get("indicators")
    if not isinstance(indicators, list) or not indicators:
        raise ValueError(f"지표 설정 배열이 비어 있거나 올바르지 않습니다: {config_path}")
    return indicators


def load_history(data_path: Path = DATA_FILE) -> dict[str, Any]:
    """기존 macro_history.json을 읽는다(파일 없으면 빈 0.2 구조 반환)."""
    if not data_path.exists():
        return {
            "schema_version": "0.2",
            "indicators": list(SHEET_METRIC_COLS),
            "processed_hashes": {},
            "records": [],
        }
    data = json.loads(data_path.read_text(encoding="utf-8-sig"))
    if not isinstance(data.get("records"), list):
        data["records"] = []
    if not isinstance(data.get("indicators"), list):
        data["indicators"] = list(SHEET_METRIC_COLS)
    if not isinstance(data.get("processed_hashes"), dict):
        data["processed_hashes"] = {}

    if not data["records"]:
        recovered = [
            val for key, val in data.items()
            if DATE_KEY_RE.match(key) and isinstance(val, dict)
        ]
        if recovered:
            data["records"] = sorted(
                (r for r in recovered if DATE_KEY_RE.match(str(r.get("date", "")))),
                key=lambda r: str(r["date"]),
            )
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


def load_manifest_dates(manifest_path: Path = MANIFEST_FILE) -> list[str]:
    """slides_manifest.json의 유효한 YYYY-MM-DD 날짜 키 목록을 반환한다."""
    if not manifest_path.exists():
        return []
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        log_message("경고", f"slides_manifest.json 로드 실패 ({manifest_path}): {type(exc).__name__}: {exc}")
        return []
    dates_obj = raw.get("dates")
    if not isinstance(dates_obj, dict):
        return []
    valid: list[str] = []
    for key in dates_obj.keys():
        if isinstance(key, str) and DATE_KEY_RE.match(key):
            try:
                validate_date_str(key)
                valid.append(key)
            except ValueError:
                continue
    return sorted(set(valid))


def collect_target_dates(
    today_kst: str,
    explicit_date: str | None,
    manifest_dates: list[str],
    backfill_days: int = AUTO_BACKFILL_DAYS,
) -> list[str]:
    """자동 백필 대상 날짜(manifest 누락 날짜 + 최근 N일) 목록을 생성한다."""
    if explicit_date:
        return [explicit_date]
    base_dt = datetime.strptime(today_kst, "%Y-%m-%d")
    recent_dates = [
        (base_dt - timedelta(days=offset)).strftime("%Y-%m-%d")
        for offset in range(backfill_days - 1, -1, -1)
    ]
    return sorted(set(manifest_dates) | set(recent_dates) | {today_kst})


def sync_top_level_dates(data: dict[str, Any]) -> None:
    """records와 최상위 YYYY-MM-DD 키를 정렬·동기화한다(대시보드 호환 유지)."""
    data["records"] = sorted(
        (r for r in data["records"] if isinstance(r, dict) and r.get("date")),
        key=lambda r: str(r["date"]),
    )
    for key in [k for k in list(data.keys()) if DATE_KEY_RE.match(k)]:
        del data[key]
    for rec in data["records"]:
        date_key = str(rec["date"])
        if DATE_KEY_RE.match(date_key):
            data[date_key] = rec


def evaluate_signal(
    spec: dict[str, Any],
    latest_val: float | None,
    prev_val: float | None,
) -> tuple[str, float | None]:
    """직전 확정치와 전일 종가를 비교해 상태 플래그와 변동폭을 반환한다.

    - us10y (abs_pp): %p 절대차
    - fear_greed (abs_pt): pt 절대차
    - 그 외 8종 (pct): % 등락률
    """
    if latest_val is None or not math.isfinite(latest_val):
        return "결측", None

    if prev_val is None or not math.isfinite(prev_val):
        return "정상", None

    if math.isclose(latest_val, prev_val, rel_tol=0.0, abs_tol=1e-12):
        return "휴장확인", 0.0

    threshold_type = spec.get("threshold_type", "pct")
    threshold = float(spec.get("spike_threshold", 3.0))

    if threshold_type == "abs_pp":
        diff_pp = round(latest_val - prev_val, 4)
        return ("급변", diff_pp) if abs(diff_pp) >= threshold else ("정상", diff_pp)

    if threshold_type == "abs_pt":
        diff_pt = round(latest_val - prev_val, 2)
        return ("급변", diff_pt) if abs(diff_pt) >= threshold else ("정상", diff_pt)

    if prev_val == 0:
        return "결측", None
    pct_change = round(((latest_val - prev_val) / prev_val) * 100.0, 2)
    return ("급변", pct_change) if abs(pct_change) >= threshold else ("정상", pct_change)


def fetch_indicator_series(
    yf_mod: Any,
    spec: dict[str, Any],
    start_date: str,
    end_date: str,
) -> list[tuple[str, float]]:
    """단일 yfinance 지표의 지정 기간 일봉 Close(배당 미조정) 종가 시계열을 조회한다."""
    code = spec["code"]
    ticker = spec.get("ticker")
    if not ticker:
        return []

    start_dt = datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=LOOKBACK_DAYS)
    end_dt = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)

    try:
        # HYG 포함 전 종목 배당 미조정 실제 Close 종가 강제 (auto_adjust=False, Adj Close 금지)
        hist = yf_mod.Ticker(ticker).history(
            start=start_dt.strftime("%Y-%m-%d"),
            end=end_dt.strftime("%Y-%m-%d"),
            interval="1d",
            auto_adjust=False,
        )
    except Exception as exc:
        log_message("오류", f"{code}({ticker}) 수집 실패: {type(exc).__name__}: {exc}")
        return []

    if hist is None or getattr(hist, "empty", True) or "Close" not in hist.columns:
        log_message("경고", f"{code}({ticker}) 데이터 비어 있음 -> 결측 처리")
        return []

    closes_by_date: dict[str, float] = {}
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
        if DATE_KEY_RE.match(row_date):
            closes_by_date[row_date] = fval

    return sorted(closes_by_date.items(), key=lambda item: item[0])


def fetch_cnn_fear_greed() -> dict[str, Any] | None:
    """CNN 공포·탐욕 지수(fear_greed) 오늘 수치를 조회한다(실패/차단 시 None 반환, 전체 실패 금지)."""
    req = urllib.request.Request(
        CNN_FEAR_GREED_URL,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://edition.cnn.com/markets/fear-and-greed",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        log_message("경고", f"fear_greed(CNN) 수집 실패/차단 -> N/A 처리: {type(exc).__name__}: {exc}")
        return None

    fg = payload.get("fear_and_greed") if isinstance(payload, dict) else None
    if not isinstance(fg, dict):
        log_message("경고", "fear_greed(CNN) 응답 형식 불일치 -> N/A 처리")
        return None

    score = fg.get("score")
    prev_close = fg.get("previous_close")
    rating = fg.get("rating")
    ts = str(fg.get("timestamp", ""))
    close_date = ts[:10] if len(ts) >= 10 and DATE_KEY_RE.match(ts[:10]) else None

    if not is_valid_number(score):
        log_message("경고", "fear_greed(CNN) score 값 없음 -> N/A 처리")
        return None

    return {
        "score": round(float(score), 1),
        "previous_close": round(float(prev_close), 1) if is_valid_number(prev_close) else None,
        "rating": str(rating).strip().lower() if isinstance(rating, str) and rating.strip() else None,
        "close_date": close_date,
    }


def match_indicator_for_date(
    spec: dict[str, Any],
    closes: list[tuple[str, float]],
    target_date: str,
    today_kst: str,
    cnn_today: dict[str, Any] | None = None,
    log_warnings: bool = True,
) -> dict[str, Any]:
    """KST 브리핑 날짜 기준으로 각 지표의 값을 정합한다."""
    code = spec["code"]
    source_name = str(spec.get("source", "yfinance"))
    decimals = int(spec.get("decimals", 2))
    expected_close_date = (datetime.strptime(target_date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")

    # 공포탐욕(fear_greed): 과거 구간은 N/A, 오늘부터만 일일 자동 수집(차단/실패 시 N/A 허용)
    if code == "fear_greed" or spec.get("daily_only"):
        if target_date < today_kst or cnn_today is None:
            return {
                "value": "N/A",
                "status": "N/A",
                "change": None,
                "as_of_date": None,
                "close_date": None,
                "source": "cnn",
                "is_ffill": False,
            }
        val = round(float(cnn_today["score"]), decimals)
        prev_val = cnn_today.get("previous_close")
        status, change = evaluate_signal(spec, val, prev_val)
        close_date = cnn_today.get("close_date") or expected_close_date
        return {
            "value": val,
            "status": status,
            "change": change,
            "as_of_date": close_date,
            "close_date": close_date,
            "source": "cnn",
            "is_ffill": bool(close_date < expected_close_date),
            "rating": cnn_today.get("rating"),
        }

    # yfinance 시계열 자체가 비어 있는 경우 (수집 실패) -> 결측(None)
    if not closes:
        if log_warnings:
            log_message("경고", f"{code}({spec.get('ticker')}) 시계열 비어 있음 -> 결측 처리")
        return {
            "value": None,
            "status": "결측",
            "change": None,
            "as_of_date": None,
            "close_date": None,
            "source": source_name,
            "is_ffill": False,
        }

    first_available_date = closes[0][0]
    # 상장/확보 이전 구간 (예: MOVE 최장 확보 이전) -> N/A
    if expected_close_date < first_available_date:
        return {
            "value": "N/A",
            "status": "N/A",
            "change": None,
            "as_of_date": None,
            "close_date": None,
            "source": source_name,
            "is_ffill": False,
        }

    eligible = [(d, v) for d, v in closes if d <= expected_close_date]
    close_date, raw_latest = eligible[-1]
    is_ffill = close_date < expected_close_date
    latest_val = round(raw_latest, decimals)
    prev_val = round(eligible[-2][1], decimals) if len(eligible) >= 2 else None

    status, change = evaluate_signal(spec, latest_val, prev_val)
    if log_warnings:
        if is_ffill:
            log_message("정보", f"{code}({spec.get('ticker')}) 휴장/주말 forward-fill: target={target_date}, close_date={close_date}")
        if status == "휴장확인":
            log_message("경고", f"{code}({spec.get('ticker')}) 전일 대비 동일값({latest_val}, 기준일={close_date}) -> 휴장확인")
        elif status == "급변":
            unit = spec.get("change_unit", "%")
            log_message("경고", f"{code}({spec.get('ticker')}) 급변 감지: {latest_val} ({change:+}{unit}, 기준일={close_date})")

    return {
        "value": latest_val,
        "status": status,
        "change": change,
        "as_of_date": close_date,
        "close_date": close_date,
        "source": source_name,
        "is_ffill": is_ffill,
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
    backfill_missing: bool = True,
    force: bool = False,
) -> tuple[str, int, int, int]:
    """수집 결과를 macro_history 구조에 비파괴로 병합한다."""
    indicator_codes = [s["code"] for s in specs]
    data["schema_version"] = "0.2"
    data["indicators"] = indicator_codes

    expected_close_date = (datetime.strptime(target_date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    as_of_candidates = sorted(
        info["close_date"] for info in fetched.values() if info.get("close_date")
    )
    record_as_of = as_of_candidates[-1] if as_of_candidates else None

    existing = next((r for r in data["records"] if r.get("date") == target_date), None)

    filled = 0
    skipped = 0
    missing = 0

    if existing is None:
        metrics: dict[str, float | str | None] = {}
        status_flags: dict[str, str] = {}
        flags: dict[str, str] = {}
        changes: dict[str, float | None] = {}
        as_of_dates: dict[str, str | None] = {}
        meta: dict[str, dict[str, Any]] = {}

        for code in indicator_codes:
            info = fetched[code]
            val = info["value"]
            close_date = info.get("close_date")
            metrics[code] = val
            status_flags[code] = info["status"]
            changes[code] = info["change"]
            as_of_dates[code] = close_date
            meta[code] = {
                "close_date": close_date,
                "source": info.get("source", "yfinance"),
                "is_ffill": bool(info.get("is_ffill", False)),
            }
            if info.get("rating"):
                meta[code]["rating"] = info["rating"]
            if val is None or info["status"] == "결측":
                flags[code] = "결측"
                missing += 1
            elif val == "N/A":
                filled += 1
            elif info["status"] in ("급변", "휴장확인"):
                flags[code] = info["status"]
                filled += 1
            else:
                filled += 1

        data["records"].append({
            "date": target_date,
            "as_of_date": record_as_of,
            "snapshot_at": snapshot_at,
            "missing": missing,
            "metrics": metrics,
            "status_flags": status_flags,
            "flags": flags,
            "changes": changes,
            "as_of_dates": as_of_dates,
            "meta": meta,
        })
        return "신규 추가", filled, skipped, missing

    if not backfill_missing and not force:
        skipped = len(indicator_codes)
        return "스킵(기존 날짜 존재)", filled, skipped, missing

    metrics = existing.setdefault("metrics", {})
    status_flags = existing.setdefault("status_flags", {})
    flags = existing.setdefault("flags", {})
    changes = existing.setdefault("changes", {})
    as_of_dates = existing.setdefault("as_of_dates", {})
    meta = existing.setdefault("meta", {})
    meta_updated = False

    for code in indicator_codes:
        cur_val = metrics.get(code)
        has_valid_num = is_valid_number(cur_val)
        info = fetched[code]
        new_val = info["value"]
        close_date = info.get("close_date")

        # 비파괴 보호: --force가 아니면 기존 정상 숫자 값 보존 (결측 rating 메타만 보완)
        if has_valid_num and not force:
            if code not in meta or not isinstance(meta.get(code), dict):
                existing_close = as_of_dates.get(code) or existing.get("as_of_date")
                meta[code] = {
                    "close_date": existing_close,
                    "source": info.get("source", "yfinance"),
                    "is_ffill": bool(existing_close and existing_close < expected_close_date),
                }
                meta_updated = True
            if info.get("rating") and not meta[code].get("rating"):
                meta[code]["rating"] = info["rating"]
                meta_updated = True
            skipped += 1
            continue

        # --force여도 새 수집이 실패(None)하면 기존 정상 숫자 값 보호
        if new_val is None:
            if has_valid_num:
                skipped += 1
                continue
            metrics[code] = None
            status_flags[code] = "결측"
            flags[code] = "결측"
            as_of_dates[code] = None
            changes[code] = None
            meta[code] = {
                "close_date": None,
                "source": info.get("source", "yfinance"),
                "is_ffill": False,
            }
            missing += 1
        elif new_val == "N/A":
            if has_valid_num and not force:
                skipped += 1
                continue
            metrics[code] = "N/A"
            status_flags[code] = "N/A"
            flags.pop(code, None)
            as_of_dates[code] = None
            changes[code] = None
            meta[code] = {
                "close_date": None,
                "source": info.get("source", "yfinance"),
                "is_ffill": False,
            }
            filled += 1
        else:
            metrics[code] = new_val
            status_flags[code] = info["status"]
            changes[code] = info["change"]
            as_of_dates[code] = close_date
            meta[code] = {
                "close_date": close_date,
                "source": info.get("source", "yfinance"),
                "is_ffill": bool(info.get("is_ffill", False)),
            }
            if info.get("rating"):
                meta[code]["rating"] = info["rating"]
            if info["status"] in ("급변", "휴장확인"):
                flags[code] = info["status"]
            else:
                flags.pop(code, None)
            filled += 1

    final_missing = sum(1 for code in indicator_codes if metrics.get(code) is None)
    existing["missing"] = final_missing
    missing = final_missing

    if filled > 0 or meta_updated:
        existing["snapshot_at"] = snapshot_at
        if record_as_of and (force or not existing.get("as_of_date")):
            existing["as_of_date"] = record_as_of
    mode_label = "전면 재수집(--force)" if force else "결측 보완"
    return mode_label, filled, skipped, missing


def record_needs_backfill(
    record: dict[str, Any] | None,
    indicator_codes: list[str],
    target_date: str,
    today_kst: str,
) -> bool:
    """레코드가 없거나 결측(null)/누락 메타가 있으면 보완 대상으로 판정한다."""
    if record is None:
        return True
    metrics = record.get("metrics")
    meta = record.get("meta")
    if not isinstance(metrics, dict) or not isinstance(meta, dict):
        return True
    for code in indicator_codes:
        val = metrics.get(code)
        if val is None:
            return True
        if target_date == today_kst and code == "fear_greed" and val == "N/A":
            return True
        if code not in meta or not isinstance(meta.get(code), dict):
            return True
    return False


def format_updated_at_short(snapshot_at: str | None) -> str:
    """시트 O열 형식(YYYY-MM-DD HH:MM)으로 정리한다."""
    if not snapshot_at:
        return datetime.now(tz=KST).strftime("%Y-%m-%d %H:%M")
    text = str(snapshot_at).strip()
    if len(text) >= 16 and text[4] == "-" and text[7] == "-" and text[10] == " ":
        return text[:16]
    return datetime.now(tz=KST).strftime("%Y-%m-%d %H:%M")


def record_to_sheet_row(record: dict[str, Any]) -> list[Any]:
    """내부 레코드를 macro_10y 탭 A~O열(15열) 행으로 변환한다."""
    metrics = record.get("metrics") if isinstance(record.get("metrics"), dict) else {}
    meta = record.get("meta") if isinstance(record.get("meta"), dict) else {}
    as_of_dates = record.get("as_of_dates") if isinstance(record.get("as_of_dates"), dict) else {}

    row: list[Any] = [str(record.get("date", ""))]
    sources: set[str] = set()
    any_ffill = False

    for code in SHEET_METRIC_COLS:
        val = metrics.get(code)
        if val is None:
            row.append("N/A" if code == "fear_greed" else "")
        else:
            row.append(val)
        item_meta = meta.get(code) if isinstance(meta.get(code), dict) else {}
        if item_meta.get("is_ffill"):
            any_ffill = True
        src = item_meta.get("source")
        if src and is_valid_number(val):
            sources.add(str(src))

    close_date_us = (
        as_of_dates.get("spx")
        or as_of_dates.get("us10y")
        or record.get("as_of_date")
        or ""
    )
    if "yfinance" in sources and "cnn" in sources:
        source_val = "yfinance,cnn"
    elif "yfinance" in sources:
        source_val = "yfinance"
    elif "cnn" in sources:
        source_val = "cnn"
    else:
        source_val = "yfinance"

    row.extend([
        str(close_date_us),
        "TRUE" if any_ffill else "FALSE",
        source_val,
        format_updated_at_short(record.get("snapshot_at")),
    ])
    return row


def save_csv_atomic(records: list[dict[str, Any]], csv_path: Path = CSV_10Y_FILE) -> None:
    """10년 시계열 레코드를 macro_10y 시트 양식(A~O열) CSV로 원자적 저장한다."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = csv_path.with_suffix(".csv.tmp")
    with tmp_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(SHEET_HEADERS_MACRO)
        for rec in sorted(records, key=lambda r: str(r.get("date", ""))):
            writer.writerow(record_to_sheet_row(rec))
    os.replace(tmp_path, csv_path)


def _parse_sheet_cell_value(raw: Any) -> float | str | None:
    """시트 B~K열 값을 숫자, "N/A", 또는 결측(None)으로 변환한다."""
    if raw is None:
        return None
    text = str(raw).strip()
    if text == "":
        return None
    if text.upper() == "N/A":
        return "N/A"
    try:
        val = float(text.replace(",", ""))
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def sheet_rows_to_records(rows: list[list[Any]], specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Google Sheets macro_10y 탭의 전체 행(헤더 포함)을 내부 레코드 목록으로 변환한다."""
    if len(rows) <= 1:
        return []
    headers = [str(h).strip() for h in rows[0]]
    col_idx = {h: i for i, h in enumerate(headers)}
    spec_by_code = {s["code"]: s for s in specs}

    raw_rows: list[tuple[str, list[Any]]] = []
    for r in rows[1:]:
        date_pos = col_idx.get("date", 0)
        if date_pos >= len(r):
            continue
        date_str = str(r[date_pos]).strip()
        if DATE_KEY_RE.match(date_str):
            raw_rows.append((date_str, r))
    raw_rows.sort(key=lambda item: item[0])

    records: list[dict[str, Any]] = []
    prev_num_by_code: dict[str, float] = {}

    for date_str, r in raw_rows:
        close_date_us = str(r[col_idx["close_date_us"]]).strip() if "close_date_us" in col_idx and col_idx["close_date_us"] < len(r) else ""
        is_ffill_raw = str(r[col_idx["is_ffill"]]).strip().upper() if "is_ffill" in col_idx and col_idx["is_ffill"] < len(r) else "FALSE"
        is_ffill = is_ffill_raw in ("TRUE", "1", "YES", "Y")
        source_val = str(r[col_idx["source"]]).strip() if "source" in col_idx and col_idx["source"] < len(r) else "yfinance"
        updated_at = str(r[col_idx["updated_at"]]).strip() if "updated_at" in col_idx and col_idx["updated_at"] < len(r) else ""

        metrics: dict[str, float | str | None] = {}
        status_flags: dict[str, str] = {}
        flags: dict[str, str] = {}
        changes: dict[str, float | None] = {}
        as_of_dates: dict[str, str | None] = {}
        meta: dict[str, dict[str, Any]] = {}
        missing = 0

        for code in SHEET_METRIC_COLS:
            idx = col_idx.get(code)
            parsed = _parse_sheet_cell_value(r[idx]) if idx is not None and idx < len(r) else None
            metrics[code] = parsed
            item_src = "cnn" if code == "fear_greed" else ("yfinance" if "yfinance" in source_val else (source_val or "yfinance"))
            as_of_dates[code] = (close_date_us or None) if is_valid_number(parsed) else None
            meta[code] = {
                "close_date": as_of_dates[code],
                "source": item_src,
                "is_ffill": is_ffill if is_valid_number(parsed) else False,
            }
            if parsed is None:
                status_flags[code] = "결측"
                flags[code] = "결측"
                changes[code] = None
                missing += 1
            elif parsed == "N/A":
                status_flags[code] = "N/A"
                changes[code] = None
            else:
                spec = spec_by_code.get(code, {"code": code, "threshold_type": "pct", "spike_threshold": 3.0})
                prev_val = prev_num_by_code.get(code)
                status, chg = evaluate_signal(spec, float(parsed), prev_val)
                status_flags[code] = status
                changes[code] = chg
                if status in ("급변", "휴장확인"):
                    flags[code] = status
                prev_num_by_code[code] = float(parsed)

        records.append({
            "date": date_str,
            "as_of_date": close_date_us or None,
            "snapshot_at": f"{updated_at}:00 KST" if len(updated_at) == 16 else updated_at,
            "missing": missing,
            "metrics": metrics,
            "status_flags": status_flags,
            "flags": flags,
            "changes": changes,
            "as_of_dates": as_of_dates,
            "meta": meta,
        })

    return records


def open_macro_worksheet() -> Any | None:
    """환경변수(GOOGLE_SERVICE_ACCOUNT_JSON, GOOGLE_SHEET_ID)로 Google Sheets 워크시트를 연다."""
    sa_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    sheet_id = os.environ.get("GOOGLE_SHEET_ID", "").strip()
    if not sa_json or not sheet_id:
        log_message(
            "오류",
            "GOOGLE_SERVICE_ACCOUNT_JSON 또는 GOOGLE_SHEET_ID 환경변수가 설정되지 않았습니다 (GitHub Actions 전용).",
        )
        return None
    try:
        import gspread  # type: ignore
        from google.oauth2.service_account import Credentials  # type: ignore
    except ImportError:
        log_message(
            "오류",
            f"gspread/google-auth가 설치되어 있지 않습니다. 수동 설치 명령: {SHEETS_INSTALL_HINT}",
        )
        return None

    try:
        creds_info = json.loads(sa_json)
        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        creds = Credentials.from_service_account_info(creds_info, scopes=scopes)
        client = gspread.authorize(creds)
        spreadsheet = client.open_by_key(sheet_id)
        try:
            ws = spreadsheet.worksheet(SHEET_TAB_MACRO)
        except Exception:
            ws = spreadsheet.add_worksheet(title=SHEET_TAB_MACRO, rows=4000, cols=len(SHEET_HEADERS_MACRO))
            ws.append_row(SHEET_HEADERS_MACRO, value_input_option="RAW")
        return ws
    except Exception as exc:
        log_message("오류", f"Google Sheets 연결 실패: {type(exc).__name__}: {exc}")
        return None


def upsert_records_to_sheet(
    ws: Any,
    records: list[dict[str, Any]],
    force: bool = False,
) -> tuple[int, int]:
    """macro_10y 탭(A~O열)에 날짜 기준으로 비파괴 upsert(신규 추가 또는 결측/N/A 보완)한다."""
    existing_rows = ws.get_all_values()
    if not existing_rows:
        ws.update("A1", [SHEET_HEADERS_MACRO], value_input_option="RAW")
        existing_rows = [SHEET_HEADERS_MACRO]

    row_index_by_date: dict[str, int] = {}
    row_data_by_date: dict[str, list[str]] = {}
    for idx, r in enumerate(existing_rows[1:], start=2):
        if r and DATE_KEY_RE.match(str(r[0]).strip()):
            d = str(r[0]).strip()
            row_index_by_date[d] = idx
            row_data_by_date[d] = r

    updates: list[dict[str, Any]] = []
    appends: list[list[Any]] = []

    for rec in sorted(records, key=lambda item: str(item.get("date", ""))):
        date_key = str(rec.get("date", "")).strip()
        if not DATE_KEY_RE.match(date_key):
            continue
        new_row = record_to_sheet_row(rec)
        if date_key not in row_index_by_date:
            appends.append(new_row)
            continue

        cur_row = list(row_data_by_date[date_key])
        while len(cur_row) < len(SHEET_HEADERS_MACRO):
            cur_row.append("")
        merged_row = cur_row[: len(SHEET_HEADERS_MACRO)]
        changed = False
        for i in range(1, len(SHEET_HEADERS_MACRO)):
            cur_cell = str(merged_row[i]).strip()
            new_cell = new_row[i]
            new_text = "" if new_cell is None else str(new_cell).strip()
            if force and new_text != "":
                if cur_cell != new_text:
                    merged_row[i] = new_cell
                    changed = True
            elif cur_cell in ("", "N/A") and new_text not in ("", "N/A"):
                merged_row[i] = new_cell
                changed = True
            elif cur_cell == "" and new_text == "N/A":
                merged_row[i] = new_cell
                changed = True
        if changed:
            row_num = row_index_by_date[date_key]
            updates.append({"range": f"A{row_num}:O{row_num}", "values": [merged_row]})

    if updates:
        ws.batch_update(updates, value_input_option="USER_ENTERED")
    if appends:
        ws.append_rows(appends, value_input_option="USER_ENTERED")
    return len(appends), len(updates)


def export_macro_datasets(
    all_records: list[dict[str, Any]],
    indicators: list[str],
    processed_hashes: dict[str, Any] | None = None,
    today_kst: str | None = None,
) -> tuple[int, int]:
    """전체 레코드를 data/macro_10y.json, data/macro_10y.csv, data/macro_history.json(최근 90일)으로 내보낸다."""
    if today_kst is None:
        today_kst = datetime.now(tz=KST).strftime("%Y-%m-%d")
    sorted_all = sorted(
        (r for r in all_records if isinstance(r, dict) and r.get("date")),
        key=lambda r: str(r["date"]),
    )
    cutoff_90 = (datetime.strptime(today_kst, "%Y-%m-%d") - timedelta(days=HISTORY_EXPORT_DAYS - 1)).strftime("%Y-%m-%d")
    recent_90 = [r for r in sorted_all if str(r["date"]) >= cutoff_90]

    data_10y: dict[str, Any] = {
        "schema_version": "0.2",
        "indicators": indicators,
        "records": sorted_all,
    }
    sync_top_level_dates(data_10y)
    save_history_atomic(data_10y, DATA_10Y_FILE)
    save_csv_atomic(sorted_all, CSV_10Y_FILE)

    data_history: dict[str, Any] = {
        "schema_version": "0.2",
        "indicators": indicators,
        "processed_hashes": processed_hashes if isinstance(processed_hashes, dict) else {},
        "records": recent_90,
    }
    sync_top_level_dates(data_history)
    save_history_atomic(data_history, DATA_FILE)
    return len(sorted_all), len(recent_90)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="KST 브리핑 날짜 기준으로 10종 거시 지표를 정합 적재·백필하고 Google Sheets(SSOT)와 연동합니다."
    )
    parser.add_argument("--date", default=None, help="저장 기준 날짜 YYYY-MM-DD (미지정 시 자동 백필)")
    parser.add_argument("--once", action="store_true", help="1회 실행 후 종료합니다(자동 실행/검증용 플래그).")
    parser.add_argument("--force", action="store_true", help="기존 정상 값도 새로 수집한 유효값으로 전면 재수집·갱신합니다.")
    parser.add_argument("--dry-run", action="store_true", help="파일/시트를 수정하지 않고 수집·판정 결과만 출력합니다.")
    parser.add_argument(
        "--backfill-10y",
        action="store_true",
        help="최근 10년치(약 3,652일)를 백필하고 data/macro_10y.json, data/macro_10y.csv, data/macro_history.json(90일)을 생성합니다.",
    )
    parser.add_argument(
        "--sync-sheets",
        action="store_true",
        help="Google Sheets macro_10y 탭에 upsert합니다(GitHub Actions 전용, 로컬 미사용).",
    )
    parser.add_argument(
        "--export-sheets",
        action="store_true",
        help="Google Sheets macro_10y 탭에서 data/macro_10y.json(10년) 및 data/macro_history.json(최근 90일)을 내보냅니다.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    now_kst = datetime.now(tz=KST)
    today_kst = now_kst.strftime("%Y-%m-%d")
    snapshot_at = now_kst.strftime("%Y-%m-%d %H:%M:%S KST")

    explicit_date: str | None = None
    if args.date:
        try:
            explicit_date = validate_date_str(args.date)
        except ValueError:
            log_message("오류", f"--date 형식이 올바르지 않습니다(YYYY-MM-DD 필요): {args.date}")
            return 1

    try:
        specs = load_indicators_config()
    except Exception as exc:
        log_message("오류", f"설정 파일 로드 실패 ({CONFIG_FILE}): {type(exc).__name__}: {exc}")
        return 1

    indicator_codes = [s["code"] for s in specs]

    try:
        data = load_history()
    except Exception as exc:
        log_message("오류", f"데이터 파일 로드 실패 ({DATA_FILE}): {type(exc).__name__}: {exc}")
        return 1

    if args.export_sheets:
        ws = open_macro_worksheet()
        if ws is None:
            return 1
        try:
            sheet_records = sheet_rows_to_records(ws.get_all_values(), specs)
            total_10y, recent_90 = export_macro_datasets(
                all_records=sheet_records,
                indicators=indicator_codes,
                processed_hashes=data.get("processed_hashes"),
                today_kst=today_kst,
            )
            log_message("정보", f"Sheets 내보내기 완료: macro_10y={total_10y}일, macro_history(90일)={recent_90}일")
            return 0
        except Exception as exc:
            log_message("오류", f"Sheets 내보내기 실패: {type(exc).__name__}: {exc}")
            return 1

    manifest_dates = load_manifest_dates()
    backfill_window = BACKFILL_10Y_DAYS if args.backfill_10y else AUTO_BACKFILL_DAYS

    if args.backfill_10y and DATA_10Y_FILE.exists():
        try:
            data_10y = load_history(DATA_10Y_FILE)
            merged_by_date: dict[str, dict[str, Any]] = {
                r["date"]: r for r in data_10y.get("records", []) if isinstance(r, dict) and r.get("date")
            }
            for r in data.get("records", []):
                if isinstance(r, dict) and r.get("date") and r["date"] not in merged_by_date:
                    merged_by_date[r["date"]] = r
            data["records"] = list(merged_by_date.values())
        except Exception as exc:
            log_message("경고", f"기존 macro_10y.json 로드 실패(무시 후 계속): {type(exc).__name__}: {exc}")

    target_dates = collect_target_dates(today_kst, explicit_date, manifest_dates, backfill_window)
    existing_by_date = {r.get("date"): r for r in data["records"] if r.get("date")}

    if args.force:
        dates_to_process = target_dates
    else:
        dates_to_process = [
            d for d in target_dates
            if record_needs_backfill(existing_by_date.get(d), indicator_codes, d, today_kst)
        ]

    if not dates_to_process:
        log_message("스킵", f"처리할 누락/결측 날짜가 없습니다 (대상={len(target_dates)}일, 오늘={today_kst}).")
        if args.sync_sheets and not args.dry_run:
            ws = open_macro_worksheet()
            if ws is None:
                return 1
            try:
                appended, updated = upsert_records_to_sheet(ws, data["records"], force=args.force)
                log_message("정보", f"Sheets 동기화 완료: 신규={appended}행, 갱신={updated}행")
            except Exception as exc:
                log_message("오류", f"Sheets 동기화 실패: {type(exc).__name__}: {exc}")
                return 1
        return 0

    yf_mod = load_yfinance()
    if yf_mod is None:
        return 1

    start_date = dates_to_process[0]
    end_date = dates_to_process[-1]
    log_message(
        "정보",
        f"10종 매크로 수집 시작: 대상={len(dates_to_process)}일({start_date}~{end_date}), "
        f"backfill_10y={args.backfill_10y}, force={args.force}, sync_sheets={args.sync_sheets}, dry_run={args.dry_run}",
    )

    series_by_code: dict[str, list[tuple[str, float]]] = {}
    for spec in specs:
        if spec.get("ticker"):
            series_by_code[spec["code"]] = fetch_indicator_series(yf_mod, spec, start_date, end_date)
        else:
            series_by_code[spec["code"]] = []

    cnn_today = fetch_cnn_fear_greed() if today_kst in dates_to_process else None

    total_filled = 0
    total_skipped = 0
    total_missing = 0
    touched_dates: list[str] = []

    for target_date in dates_to_process:
        fetched = {
            spec["code"]: match_indicator_for_date(
                spec=spec,
                closes=series_by_code[spec["code"]],
                target_date=target_date,
                today_kst=today_kst,
                cnn_today=cnn_today,
                log_warnings=(target_date == end_date),
            )
            for spec in specs
        }
        action, filled, skipped, missing = merge_record(
            data=data,
            specs=specs,
            target_date=target_date,
            snapshot_at=snapshot_at,
            fetched=fetched,
            backfill_missing=True,
            force=args.force,
        )
        total_filled += filled
        total_skipped += skipped
        total_missing += missing
        touched_dates.append(target_date)
        if not args.backfill_10y or target_date in (start_date, end_date):
            log_message(
                "정보",
                f"날짜 처리 ({action}): date={target_date}, 반영={filled}, 보호스킵={skipped}, 결측={missing}",
            )

    sync_top_level_dates(data)

    if args.dry_run:
        preview_record = data.get(end_date)
        log_message(
            "정보",
            f"[DRY-RUN] 저장 생략: 대상={len(touched_dates)}일, 총반영={total_filled}, "
            f"총보호스킵={total_skipped}, 총결측={total_missing}",
        )
        print(json.dumps(preview_record, ensure_ascii=False, indent=2))
        return 0

    try:
        if args.backfill_10y:
            total_10y, recent_90 = export_macro_datasets(
                all_records=data["records"],
                indicators=indicator_codes,
                processed_hashes=data.get("processed_hashes"),
                today_kst=today_kst,
            )
            log_message(
                "정보",
                f"10년 백필 저장 완료: macro_10y={total_10y}일(JSON/CSV), macro_history(90일)={recent_90}일",
            )
        else:
            save_history_atomic(data)
    except OSError as exc:
        log_message("오류", f"데이터 파일 저장 실패 ({DATA_FILE}): {type(exc).__name__}: {exc}")
        return 1

    if args.sync_sheets:
        ws = open_macro_worksheet()
        if ws is None:
            return 1
        try:
            records_to_sync = [data[d] for d in touched_dates if isinstance(data.get(d), dict)]
            appended, updated = upsert_records_to_sheet(ws, records_to_sync, force=args.force)
            log_message("정보", f"Sheets 동기화 완료: 신규={appended}행, 갱신={updated}행")
        except Exception as exc:
            log_message("오류", f"Sheets 동기화 실패: {type(exc).__name__}: {exc}")
            return 1

    log_message(
        "정보",
        f"적재 완료: 대상={len(touched_dates)}일, 총반영={total_filled}, "
        f"총보호스킵={total_skipped}, 총결측={total_missing}",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
