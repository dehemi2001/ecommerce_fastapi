"""Import data and media files from the legacy ecommerce_django project.

Copies `ecommerce_django/media/` into `media/` and imports all domain tables
from `ecommerce_django/db.sqlite3` into the FastAPI database (preserving IDs,
soft-delete flags, M2M relations, and legacy Django password hashes so existing
accounts can sign in immediately).

Usage:
    python scripts/migrate_from_django.py
    python scripts/migrate_from_django.py --django-dir ecommerce_django --reset
"""
import argparse
import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
import shutil
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import delete, insert

from app.config import get_settings
from app.database import AsyncSessionLocal, Base, engine
from app.models import (
    Account,
    Attribute,
    AttributeValue,
    Cart,
    CartItem,
    Category,
    Company,
    Order,
    OrderProduct,
    Payment,
    Product,
    ProductConfiguration,
    ProductGallery,
    ReviewRating,
    UserProfile,
    cart_item_attribute_values,
    order_product_attribute_values,
    product_config_attribute_values,
)


def _parse_dt(val: str | None) -> datetime | None:
    if not val:
        return None
    if isinstance(val, datetime):
        return val
    text = str(val).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        dt = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _parse_date(val: str | None) -> date:
    if not val:
        return date.today()
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val)[:10])


def _parse_dec(val) -> Decimal | None:
    if val is None or val == "":
        return None
    return Decimal(str(val))


def _fetch_rows(con: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    exists = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    if not exists:
        return []
    return list(con.execute(f'SELECT * FROM "{table}"').fetchall())


def copy_media(django_dir: Path, target_media: Path) -> int:
    src_media = django_dir / "media"
    if not src_media.exists():
        print(f"No media directory at {src_media}, skipping media copy.")
        return 0
    copied = 0
    for src_file in src_media.rglob("*"):
        if src_file.is_file():
            rel = src_file.relative_to(src_media)
            dst = target_media / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst)
            copied += 1
    print(f"Copied {copied} media file(s) from {src_media} -> {target_media}")
    return copied


async def migrate_database(django_db_path: Path, reset: bool = False) -> None:
    if not django_db_path.exists():
        raise SystemExit(f"Django SQLite database not found: {django_db_path}")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    src = sqlite3.connect(django_db_path)
    src.row_factory = sqlite3.Row

    async with AsyncSessionLocal() as db:
        if reset:
            # Clear in reverse FK order
            for tbl in (
                order_product_attribute_values,
                cart_item_attribute_values,
                product_config_attribute_values,
            ):
                await db.execute(delete(tbl))
            for model in (
                OrderProduct,
                Order,
                Payment,
                CartItem,
                Cart,
                ReviewRating,
                ProductGallery,
                ProductConfiguration,
                AttributeValue,
                Attribute,
                Product,
                Category,
                UserProfile,
                Account,
                Company,
            ):
                await db.execute(delete(model))
            await db.commit()

        # 1. Company
        companies = _fetch_rows(src, "company_company")
        for r in companies:
            db.add(
                Company(
                    id=r["id"],
                    name=r["name"],
                    description=r["description"] or "",
                    logo=r["logo"] or None,
                    cover_image=r["cover_image"] or None,
                    address=r["address"] or "",
                    email=r["email"] or "",
                    phone=r["phone"] or "",
                    open_hours=r["open_hours"] or "",
                    facebook_url=r["facebook_url"] or "",
                    twitter_url=r["twitter_url"] or "",
                    instagram_url=r["instagram_url"] or "",
                    about_us=r["about_us"] or "",
                    terms_conditions=r["terms_conditions"] or "",
                    privacy_policy=r["privacy_policy"] or "",
                )
            )
        print(f"Imported {len(companies)} Company record(s)")

        # 2. Accounts & UserProfiles
        accounts = _fetch_rows(src, "accounts_account")
        for r in accounts:
            db.add(
                Account(
                    id=r["id"],
                    first_name=r["first_name"],
                    last_name=r["last_name"],
                    username=r["username"],
                    email=r["email"],
                    phone_number=r["phone_number"] or "",
                    password_hash=r["password"],
                    date_joined=_parse_dt(r["date_joined"]),
                    last_login=_parse_dt(r["last_login"]),
                    is_admin=bool(r["is_admin"]),
                    is_staff=bool(r["is_staff"]),
                    is_active=bool(r["is_active"]),
                    is_superadmin=bool(r["is_superadmin"]),
                )
            )
        await db.flush()
        print(f"Imported {len(accounts)} Account record(s)")

        profiles = _fetch_rows(src, "accounts_userprofile")
        for r in profiles:
            db.add(
                UserProfile(
                    id=r["id"],
                    user_id=r["user_id"],
                    address_line_1=r["address_line_1"] or "",
                    address_line_2=r["address_line_2"] or "",
                    profile_picture=r["profile_picture"] or None,
                    city=r["city"] or "",
                    state=r["state"] or "",
                    country=r["country"] or "",
                )
            )
        print(f"Imported {len(profiles)} UserProfile record(s)")

        # 3. Categories
        categories = _fetch_rows(src, "category_category")
        for r in categories:
            db.add(
                Category(
                    id=r["id"],
                    category_name=r["category_name"],
                    slug=r["slug"],
                    description=r["description"] or "",
                    cat_image=r["cat_image"] or None,
                    is_deleted=bool(r["is_deleted"]),
                    deleted_at=_parse_dt(r["deleted_at"]),
                )
            )
        await db.flush()
        print(f"Imported {len(categories)} Category record(s)")

        # 4. Products, Attributes, AttributeValues, Configurations, Gallery, Reviews
        products = _fetch_rows(src, "store_product")
        for r in products:
            db.add(
                Product(
                    id=r["id"],
                    product_name=r["product_name"],
                    slug=r["slug"],
                    description=r["description"] or "",
                    images=r["images"] or "",
                    is_available=bool(r["is_available"]),
                    category_id=r["category_id"],
                    created_date=_parse_dt(r["created_date"]),
                    modified_date=_parse_dt(r["modified_date"]),
                    is_deleted=bool(r["is_deleted"]),
                    deleted_at=_parse_dt(r["deleted_at"]),
                )
            )
        await db.flush()
        print(f"Imported {len(products)} Product record(s)")

        attrs = _fetch_rows(src, "store_attribute")
        for r in attrs:
            db.add(Attribute(id=r["id"], name=r["name"]))
        await db.flush()

        attr_vals = _fetch_rows(src, "store_attributevalue")
        for r in attr_vals:
            db.add(AttributeValue(id=r["id"], attribute_id=r["attribute_id"], value=r["value"]))
        await db.flush()
        print(f"Imported {len(attrs)} Attribute(s) and {len(attr_vals)} AttributeValue(s)")

        configs = _fetch_rows(src, "store_productconfiguration")
        for r in configs:
            db.add(
                ProductConfiguration(
                    id=r["id"],
                    product_id=r["product_id"],
                    stock=int(r["stock"]),
                    price=_parse_dec(r["price"]) or Decimal("0.00"),
                    is_active=bool(r["is_active"]),
                    created_date=_parse_dt(r["created_date"]),
                    updated_date=_parse_dt(r["updated_date"]),
                    configuration_signature=r["configuration_signature"] or "",
                    is_deleted=bool(r["is_deleted"]),
                    deleted_at=_parse_dt(r["deleted_at"]),
                )
            )
        await db.flush()

        cfg_avs = _fetch_rows(src, "store_productconfiguration_attribute_values")
        if cfg_avs:
            await db.execute(
                insert(product_config_attribute_values),
                [
                    {
                        "configuration_id": r["productconfiguration_id"],
                        "attribute_value_id": r["attributevalue_id"],
                    }
                    for r in cfg_avs
                ],
            )
        print(f"Imported {len(configs)} ProductConfiguration(s)")

        gallery = _fetch_rows(src, "store_productgallery")
        for r in gallery:
            db.add(ProductGallery(id=r["id"], product_id=r["product_id"], image=r["image"]))

        reviews = _fetch_rows(src, "store_reviewrating")
        for r in reviews:
            if r["user_id"] is None:
                continue
            db.add(
                ReviewRating(
                    id=r["id"],
                    product_id=r["product_id"],
                    user_id=r["user_id"],
                    subject=r["subject"] or "",
                    review=r["review"] or "",
                    rating=float(r["rating"]),
                    ip=r["ip"] or "",
                    status=bool(r["status"]),
                    created_at=_parse_dt(r["created_at"]),
                    updated_at=_parse_dt(r["updated_at"]),
                )
            )
        print(f"Imported {len(gallery)} ProductGallery item(s) and {len(reviews)} Review(s)")

        # 5. Carts & CartItems
        carts = _fetch_rows(src, "carts_cart")
        seen_cart_ids: set[str] = set()
        valid_cart_pks: set[int] = set()
        for r in carts:
            cid = r["cart_id"] or f"empty-{r['id']}"
            if cid in seen_cart_ids:
                cid = f"{cid}-{r['id']}"
            seen_cart_ids.add(cid)
            valid_cart_pks.add(r["id"])
            db.add(Cart(id=r["id"], cart_id=cid, date_added=_parse_date(r["date_added"])))
        await db.flush()

        cart_items = _fetch_rows(src, "carts_cartitem")
        for r in cart_items:
            db.add(
                CartItem(
                    id=r["id"],
                    user_id=r["user_id"],
                    product_id=r["product_id"],
                    cart_id=r["cart_id"] if r["cart_id"] in valid_cart_pks else None,
                    quantity=int(r["quantity"]),
                    is_active=bool(r["is_active"]),
                )
            )
        await db.flush()

        ci_avs = _fetch_rows(src, "carts_cartitem_attribute_values")
        if ci_avs:
            await db.execute(
                insert(cart_item_attribute_values),
                [
                    {"cart_item_id": r["cartitem_id"], "attribute_value_id": r["attributevalue_id"]}
                    for r in ci_avs
                ],
            )
        print(f"Imported {len(carts)} Cart(s) and {len(cart_items)} CartItem(s)")

        # 6. Payments, Orders, OrderProducts
        payments = _fetch_rows(src, "orders_payment")
        for r in payments:
            db.add(
                Payment(
                    id=r["id"],
                    user_id=r["user_id"],
                    payment_id=r["payment_id"],
                    payment_method=r["payment_method"],
                    amount_paid=_parse_dec(r["amount_paid"]) or Decimal("0.00"),
                    usd_amount=_parse_dec(r["usd_amount"]),
                    status=r["status"],
                    created_at=_parse_dt(r["created_at"]),
                )
            )
        await db.flush()

        orders = _fetch_rows(src, "orders_order")
        for r in orders:
            db.add(
                Order(
                    id=r["id"],
                    user_id=r["user_id"],
                    payment_id=r["payment_id"],
                    order_number=r["order_number"],
                    first_name=r["first_name"],
                    last_name=r["last_name"],
                    phone=r["phone"],
                    email=r["email"],
                    address_line_1=r["address_line_1"],
                    address_line_2=r["address_line_2"] or "",
                    country=r["country"],
                    state=r["state"],
                    city=r["city"],
                    order_note=r["order_note"] or "",
                    order_total=_parse_dec(r["order_total"]) or Decimal("0.00"),
                    status=r["status"],
                    ip=r["ip"] or "",
                    is_ordered=bool(r["is_ordered"]),
                    created_at=_parse_dt(r["created_at"]),
                    updated_at=_parse_dt(r["updated_at"]),
                )
            )
        await db.flush()

        order_products = _fetch_rows(src, "orders_orderproduct")
        for r in order_products:
            db.add(
                OrderProduct(
                    id=r["id"],
                    order_id=r["order_id"],
                    payment_id=r["payment_id"],
                    user_id=r["user_id"],
                    product_id=r["product_id"],
                    quantity=int(r["quantity"]),
                    product_price=_parse_dec(r["product_price"]) or Decimal("0.00"),
                    ordered=bool(r["ordered"]),
                    created_at=_parse_dt(r["created_at"]),
                    updated_at=_parse_dt(r["updated_at"]),
                )
            )
        await db.flush()

        op_avs = _fetch_rows(src, "orders_orderproduct_attribute_values")
        if op_avs:
            await db.execute(
                insert(order_product_attribute_values),
                [
                    {
                        "order_product_id": r["orderproduct_id"],
                        "attribute_value_id": r["attributevalue_id"],
                    }
                    for r in op_avs
                ],
            )
        print(f"Imported {len(payments)} Payment(s), {len(orders)} Order(s), {len(order_products)} OrderProduct(s)")

        await db.commit()

    src.close()
    print("Migration completed successfully!")


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate data and media from ecommerce_django.")
    parser.add_argument("--django-dir", default="ecommerce_django", help="Path to ecommerce_django folder")
    parser.add_argument("--reset", action="store_true", help="Clear existing FastAPI tables before importing")
    parser.add_argument("--skip-media", action="store_true", help="Skip copying media files")
    args = parser.parse_args()

    django_dir = Path(args.django_dir).resolve()
    settings = get_settings()
    if not args.skip_media:
        copy_media(django_dir, settings.media_root)
    asyncio.run(migrate_database(django_dir / "db.sqlite3", reset=args.reset))


if __name__ == "__main__":
    main()
