"""Find and delete orphaned media files not referenced by any database record.

Usage:
    python scripts/cleanup_orphan_media.py --dry-run
    python scripts/cleanup_orphan_media.py
"""
import argparse
import asyncio
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models import Category, Company, Product, ProductGallery, UserProfile


async def cleanup_orphans(dry_run: bool = False) -> tuple[int, list[str]]:
    settings = get_settings()
    media_root = settings.media_root
    if not media_root.exists():
        print(f"Media directory does not exist: {media_root}")
        return 0, []

    referenced: set[str] = set()
    async with AsyncSessionLocal() as db:
        for stmt in (
            select(Product.images),
            select(ProductGallery.image),
            select(Category.cat_image),
            select(Company.logo),
            select(Company.cover_image),
            select(UserProfile.profile_picture),
        ):
            for (val,) in (await db.execute(stmt)).all():
                if val:
                    referenced.add(str(val).replace("\\", "/").lstrip("/"))

    disk_files: set[str] = set()
    for dirpath, _dirnames, filenames in os.walk(media_root):
        for filename in filenames:
            full = Path(dirpath) / filename
            rel = full.relative_to(media_root).as_posix()
            disk_files.add(rel)

    orphans = sorted(disk_files - referenced)
    print(f"Referenced files in DB: {len(referenced)}")
    print(f"Files on disk: {len(disk_files)}")
    print(f"Orphan files: {len(orphans)}")

    if not orphans:
        print("No orphan files found.")
        return 0, []

    if dry_run:
        print("Dry run mode. No files deleted:")
        for orphan in orphans:
            print(f"  {orphan}")
        return 0, orphans

    deleted = 0
    for orphan in orphans:
        target = media_root / orphan
        try:
            target.unlink()
            deleted += 1
            print(f"Deleted: {orphan}")
        except OSError as exc:
            print(f"Error deleting {orphan}: {exc}", file=sys.stderr)

    print(f"Deleted {deleted} orphan file(s).")
    return deleted, orphans


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean up orphaned media files.")
    parser.add_argument("--dry-run", action="store_true", help="List orphans without deleting.")
    args = parser.parse_args()
    asyncio.run(cleanup_orphans(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
