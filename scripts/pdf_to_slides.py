#!/usr/bin/env python3
"""C:\\MarketArchive\\inbox의 PDF를 슬라이드 PNG로 변환하고 원본을 아카이브로 이동하는 스크립트.

기본 실행(--once)은 1회 스캔 후 종료하며, --watch 옵션으로 주기 감시 모드로 동작한다.
의존성: PyMuPDF(fitz). 미설치 시 임의 설치하지 않고 설치 명령만 안내한다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# KST(UTC+9) 고정 오프셋 (Windows에서 tzdata 없이 동작)
KST = timezone(timedelta(hours=9))

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INBOX_DIR = PROJECT_ROOT / "inbox"
ARCHIVE_DIR = PROJECT_ROOT / "archive"
ARCHIVE_PDF_DIR = PROJECT_ROOT / "archive_pdf"
MANIFEST_FILE = PROJECT_ROOT / "data" / "slides_manifest.json"
LOG_FILE = PROJECT_ROOT / "logs" / "pdf_sync.log"

DATE_PATTERN = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")
DIR_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
YEAR_PATTERN = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
SLIDE_NAME_PATTERN = re.compile(r"^slide_(\d{2,})\.png$", re.IGNORECASE)
INSTALL_HINT = r".\.venv\Scripts\python.exe -m pip install pymupdf"


def log_message(level: str, message: str) -> None:
    """logs\\pdf_sync.log와 표준 출력에 한국어 로그를 기록한다."""
    timestamp = datetime.now(tz=KST).strftime("%Y-%m-%d %H:%M:%S")
    line = f"{timestamp} [{level}] {message}"
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as exc:
        print(f"{timestamp} [오류] 로그 파일 기록 실패 ({LOG_FILE}): {exc}", file=sys.stderr, flush=True)


def load_fitz():
    """PyMuPDF(fitz)를 불러오며, 미설치 시 설치 명령만 안내한다."""
    try:
        import fitz  # type: ignore
    except ImportError:
        log_message(
            "오류",
            f"PyMuPDF(fitz)가 설치되어 있지 않습니다. 아래 명령으로 수동 설치 후 다시 실행하세요: {INSTALL_HINT}",
        )
        return None
    return fitz


def resolve_target_date(pdf_path: Path) -> tuple[str, str]:
    """파일명에서 YYYY-MM-DD를 찾고, 없으면 파일 수정/생성일(KST)을 반환한다."""
    for match in DATE_PATTERN.finditer(pdf_path.name):
        candidate = match.group(1)
        try:
            datetime.strptime(candidate, "%Y-%m-%d")
            return candidate, "파일명"
        except ValueError:
            continue

    stat = pdf_path.stat()
    # 수정일(st_mtime)을 우선 사용하고, 유효하지 않으면 생성일(st_ctime) 사용
    if stat.st_mtime and stat.st_mtime > 0:
        dt = datetime.fromtimestamp(stat.st_mtime, tz=KST)
        return dt.strftime("%Y-%m-%d"), "파일 수정일(KST)"
    dt = datetime.fromtimestamp(stat.st_ctime, tz=KST)
    return dt.strftime("%Y-%m-%d"), "파일 생성일(KST)"


def list_existing_slides(slides_dir: Path) -> list[Path]:
    """slides 폴더 내 기존 slide_XX.png 파일 목록을 반환한다."""
    if not slides_dir.exists():
        return []
    return sorted(
        p for p in slides_dir.iterdir()
        if p.is_file() and SLIDE_NAME_PATTERN.match(p.name)
    )


def has_matching_slides(slides_dir: Path, page_count: int) -> bool:
    """동일 페이지 수의 slide_01.png~slide_NN.png가 이미 모두 존재하는지 확인한다."""
    if not slides_dir.exists() or page_count <= 0:
        return False
    existing = list_existing_slides(slides_dir)
    if len(existing) != page_count:
        return False
    expected_names = {f"slide_{idx:02d}.png" for idx in range(1, page_count + 1)}
    existing_names = {p.name.lower() for p in existing}
    return existing_names == expected_names


def resolve_archive_year(pdf_path: Path) -> str:
    """파일명에서 YYYY를 추출하고, 실패 시 PDF 수정일(KST) 또는 현재 연도를 반환한다."""
    match = YEAR_PATTERN.search(pdf_path.name)
    if match:
        return match.group(1)
    try:
        mtime = pdf_path.stat().st_mtime
        if mtime and mtime > 0:
            return datetime.fromtimestamp(mtime, tz=KST).strftime("%Y")
    except OSError:
        pass
    return datetime.now(tz=KST).strftime("%Y")


def archive_source_pdf(pdf_path: Path) -> Path:
    """변환 성공 원본 PDF를 archive_pdf\\YYYY\\로 비파괴 이동한다(동명 충돌 시 _HHMMSS 부여)."""
    year_str = resolve_archive_year(pdf_path)
    year_dir = ARCHIVE_PDF_DIR / year_str
    year_dir.mkdir(parents=True, exist_ok=True)
    target = year_dir / pdf_path.name
    if target.exists():
        suffix = datetime.now(tz=KST).strftime("%H%M%S")
        target = year_dir / f"{pdf_path.stem}_{suffix}{pdf_path.suffix}"
        counter = 1
        while target.exists():
            target = year_dir / f"{pdf_path.stem}_{suffix}_{counter}{pdf_path.suffix}"
            counter += 1
    shutil.move(str(pdf_path), str(target))
    return target


def convert_single_pdf(fitz_mod, pdf_path: Path, dpi: int) -> str:
    """단일 PDF를 슬라이드 PNG로 변환하고 원본을 아카이브한다.

    반환값: "converted" | "skipped" | "error"
    """
    try:
        date_str, date_source = resolve_target_date(pdf_path)
    except OSError as exc:
        log_message("오류", f"파일 메타데이터 조회 실패 ({pdf_path.name}): {type(exc).__name__}: {exc}")
        return "error"

    date_dir = ARCHIVE_DIR / date_str
    slides_dir = date_dir / "slides"
    scale = dpi / 72.0
    matrix = fitz_mod.Matrix(scale, scale)

    doc = None
    try:
        doc = fitz_mod.open(str(pdf_path))
        page_count = doc.page_count
        if page_count <= 0:
            log_message("오류", f"0페이지 PDF입니다 ({pdf_path.name}, 날짜={date_str})")
            return "error"

        # 동일 페이지 수의 slide_01.png~ 가 이미 있으면 덮어쓰지 않고 스킵
        if has_matching_slides(slides_dir, page_count):
            log_message(
                "스킵",
                f"이미 동일 페이지 수({page_count}장)의 슬라이드가 존재하여 덮어쓰지 않습니다: "
                f"{pdf_path.name} -> archive/{date_str}/slides/",
            )
            return "skipped"

        # 페이지 수가 다른 기존 슬라이드가 남아 있는 경우 비파괴 보호를 위해 오류로 중단
        existing = list_existing_slides(slides_dir)
        if existing:
            log_message(
                "오류",
                f"기존 슬라이드 수({len(existing)}장)와 PDF 페이지 수({page_count}장)가 달라 "
                f"비파괴 보호를 위해 변환을 중단했습니다: {pdf_path.name} (archive/{date_str}/slides/)",
            )
            return "error"

        slides_dir.mkdir(parents=True, exist_ok=True)
        for idx, page in enumerate(doc, start=1):
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            out_path = slides_dir / f"slide_{idx:02d}.png"
            pix.save(str(out_path))

    except PermissionError as exc:
        log_message("오류", f"권한 오류 ({pdf_path.name}, 날짜={date_str}): {exc}")
        return "error"
    except Exception as exc:
        log_message("오류", f"PDF 변환 실패 ({pdf_path.name}, 날짜={date_str}): {type(exc).__name__}: {exc}")
        return "error"
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception as exc:
                log_message("경고", f"PDF 핸들 닫기 실패 ({pdf_path.name}): {type(exc).__name__}: {exc}")

    try:
        archived_pdf = archive_source_pdf(pdf_path)
    except OSError as exc:
        log_message(
            "오류",
            f"슬라이드({page_count}장) 변환은 완료됐으나 원본 PDF 이동 실패 ({pdf_path.name}): "
            f"{type(exc).__name__}: {exc}",
        )
        return "error"

    rel_archived = archived_pdf.relative_to(PROJECT_ROOT)
    log_message(
        "정보",
        f"변환 완료: {pdf_path.name} -> archive/{date_str}/slides/ ({page_count}장, {dpi} DPI, "
        f"날짜 기준={date_source}), 원본 보관={rel_archived}",
    )
    return "converted"


def update_slides_manifest(archive_dir: Path = ARCHIVE_DIR, manifest_file: Path = MANIFEST_FILE) -> int:
    """archive/ 아래 YYYY-MM-DD/slides/slide_*.png 목록을 스캔해 slides_manifest.json을 원자적 갱신한다."""
    dates_map: dict[str, list[str]] = {}
    if archive_dir.exists():
        date_dirs = sorted(
            (p for p in archive_dir.iterdir() if p.is_dir() and DIR_DATE_PATTERN.match(p.name)),
            key=lambda p: p.name,
        )
        for date_dir in date_dirs:
            slides_dir = date_dir / "slides"
            slides = [p.name for p in list_existing_slides(slides_dir)]
            if slides:
                dates_map[date_dir.name] = slides

    payload = json.dumps({"dates": dates_map}, ensure_ascii=False, indent=2) + "\n"
    try:
        manifest_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = manifest_file.with_suffix(".json.tmp")
        tmp_file.write_text(payload, encoding="utf-8")
        os.replace(tmp_file, manifest_file)
    except OSError as exc:
        log_message("오류", f"slides_manifest.json 갱신 실패 ({manifest_file}): {type(exc).__name__}: {exc}")
        return -1

    log_message("정보", f"slides_manifest.json 갱신 완료: 날짜={len(dates_map)}건 ({manifest_file.relative_to(PROJECT_ROOT) if manifest_file.is_relative_to(PROJECT_ROOT) else manifest_file})")
    return len(dates_map)


def scan_once(fitz_mod, dpi: int) -> int:
    """inbox 폴더의 PDF를 1회 스캔해 처리하고 항상 slides_manifest.json을 최신화한다."""
    if not INBOX_DIR.exists():
        log_message("오류", f"inbox 폴더가 존재하지 않습니다: {INBOX_DIR}")
        update_slides_manifest()
        return 1

    try:
        pdf_files = sorted(
            p for p in INBOX_DIR.iterdir()
            if p.is_file() and p.suffix.lower() == ".pdf"
        )
    except PermissionError as exc:
        log_message("오류", f"inbox 폴더 접근 권한 오류 ({INBOX_DIR}): {exc}")
        update_slides_manifest()
        return 1
    except OSError as exc:
        log_message("오류", f"inbox 폴더 조회 실패 ({INBOX_DIR}): {type(exc).__name__}: {exc}")
        update_slides_manifest()
        return 1

    if not pdf_files:
        log_message("정보", "스캔 완료: inbox 폴더에 처리할 PDF가 없습니다.")
        update_slides_manifest()
        return 0

    converted = 0
    skipped = 0
    errors = 0
    for pdf_path in pdf_files:
        result = convert_single_pdf(fitz_mod, pdf_path, dpi=dpi)
        if result == "converted":
            converted += 1
        elif result == "skipped":
            skipped += 1
        else:
            errors += 1

    update_slides_manifest()
    log_message("정보", f"스캔 결과: 변환={converted}, 스킵={skipped}, 오류={errors}")
    return 1 if errors > 0 else 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="C:\\MarketArchive\\inbox PDF를 슬라이드 PNG로 변환하고 원본을 아카이브로 이동합니다."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--once",
        action="store_true",
        help="1회 스캔 후 종료합니다. (기본값)",
    )
    mode.add_argument(
        "--watch",
        action="store_true",
        help="일정 간격으로 inbox 폴더를 계속 감시합니다.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=5.0,
        help="--watch 모드 스캔 간격(초, 기본값: 5)",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=200,
        help="PNG 출력 해상도 DPI (기본값: 200)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.dpi <= 0:
        log_message("오류", f"DPI는 1 이상이어야 합니다: {args.dpi}")
        return 1
    if args.interval <= 0:
        log_message("오류", f"감시 간격(--interval)은 0보다 커야 합니다: {args.interval}")
        return 1

    fitz_mod = load_fitz()
    if fitz_mod is None:
        return 1

    if args.watch:
        log_message("정보", f"감시 모드 시작 (경로={INBOX_DIR}, 간격={args.interval}초, DPI={args.dpi}, 종료=Ctrl+C)")
        try:
            while True:
                scan_once(fitz_mod, dpi=args.dpi)
                time.sleep(args.interval)
        except KeyboardInterrupt:
            log_message("정보", "감시 모드를 종료했습니다.")
            return 0

    return scan_once(fitz_mod, dpi=args.dpi)


if __name__ == "__main__":
    sys.exit(main())
