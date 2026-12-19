#!/usr/bin/env python3
"""C:\\MarketArchive 업데이트 전 롤백 스냅샷을 backups\\YYYYMMDD_HHMMSS\\ 에 생성하는 스크립트.

- 포함 대상: dashboard\\current\\, scripts\\, config\\, data\\macro_history.json
- 제외 대상: archive\\ (슬라이드 원본 용량 방지), __pycache__, *.pyc
- 보존 개수: 기본 최근 10개 유지 (--keep 옵션으로 조정 가능)
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# KST(UTC+9) 고정 오프셋
KST = timezone(timedelta(hours=9))

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKUPS_DIR = PROJECT_ROOT / "backups"

COPY_DIRS = (
    "dashboard/current",
    "scripts",
    "config",
)
COPY_FILES = (
    "data/macro_history.json",
)

# 스냅샷 폴더명 패턴: YYYYMMDD_HHMMSS (동일 초 충돌 시 _N 접미사 허용)
SNAPSHOT_NAME_RE = re.compile(r"^\d{8}_\d{6}(?:_\d+)?$")


def make_snapshot_dir(backups_dir: Path) -> Path:
    """KST 기준 고유한 YYYYMMDD_HHMMSS 스냅샷 폴더를 생성한다."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    base_name = datetime.now(tz=KST).strftime("%Y%m%d_%H%M%S")
    target = backups_dir / base_name
    counter = 1
    while target.exists():
        target = backups_dir / f"{base_name}_{counter}"
        counter += 1
    target.mkdir(parents=True, exist_ok=False)
    return target


def copy_targets(snapshot_dir: Path) -> tuple[list[str], list[str]]:
    """지정된 폴더와 파일을 스냅샷 폴더에 복사한다."""
    copied: list[str] = []
    missing: list[str] = []
    ignore_patterns = shutil.ignore_patterns("__pycache__", "*.pyc")

    for rel in COPY_DIRS:
        src = PROJECT_ROOT / rel
        if not src.exists():
            missing.append(rel)
            continue
        dst = snapshot_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst, ignore=ignore_patterns)
        copied.append(f"{rel}/")

    for rel in COPY_FILES:
        src = PROJECT_ROOT / rel
        if not src.exists():
            missing.append(rel)
            continue
        dst = snapshot_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(rel)

    return copied, missing


def prune_old_snapshots(backups_dir: Path, keep: int) -> list[str]:
    """최근 keep개 스냅샷만 남기고 오래된 스냅샷 폴더를 삭제한다."""
    if not backups_dir.exists():
        return []
    snapshots = sorted(
        (p for p in backups_dir.iterdir() if p.is_dir() and SNAPSHOT_NAME_RE.match(p.name)),
        key=lambda p: p.name,
    )
    if len(snapshots) <= keep:
        return []

    to_delete = snapshots[: len(snapshots) - keep]
    deleted: list[str] = []
    for old_dir in to_delete:
        shutil.rmtree(old_dir)
        deleted.append(old_dir.name)
    return deleted


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="MarketArchive 업데이트 전 롤백 스냅샷을 생성하고 오래된 백업을 정리합니다."
    )
    parser.add_argument(
        "--keep",
        type=int,
        default=10,
        help="유지할 최근 스냅샷 개수 (기본값: 10)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.keep < 1:
        print(f"[오류] --keep 값은 1 이상이어야 합니다: {args.keep}", file=sys.stderr)
        return 1

    try:
        snapshot_dir = make_snapshot_dir(BACKUPS_DIR)
        copied, missing = copy_targets(snapshot_dir)
        deleted = prune_old_snapshots(BACKUPS_DIR, keep=args.keep)
    except OSError as exc:
        print(f"[오류] 스냅샷 생성 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    rel_snapshot = snapshot_dir.relative_to(PROJECT_ROOT)
    print(f"[정보] 스냅샷 생성 완료: {rel_snapshot}")
    print(f"[정보] 복사 항목: {', '.join(copied) if copied else '없음'} (archive/ 제외)")
    if missing:
        print(f"[경고] 미존재 항목: {', '.join(missing)}")
    if deleted:
        print(f"[정보] 오래된 백업 삭제({len(deleted)}개, keep={args.keep}): {', '.join(deleted)}")
    else:
        print(f"[정보] 백업 정리 대상 없음 (keep={args.keep})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
