from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Account,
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
)
from app.seed import seed_database


async def test_seed_database_catalog_only_and_idempotent(db_session: AsyncSession):
    first = await seed_database(db_session)
    assert first["company_created"] == 1
    assert first["categories_created"] == 3
    assert first["attributes_created"] == 2
    assert first["attribute_values_created"] == 7
    assert first["products_created"] == 12
    assert first["configurations_created"] == 22
    assert first["gallery_created"] == 36

    # Re-running must be a no-op
    second = await seed_database(db_session)
    assert all(val == 0 for val in second.values())

    # Confirm catalog rows exist
    assert (await db_session.execute(select(func.count(Company.id)))).scalar() == 1
    assert (await db_session.execute(select(func.count(Category.id)))).scalar() == 3
    assert (await db_session.execute(select(func.count(Product.id)))).scalar() == 12
    assert (await db_session.execute(select(func.count(ProductConfiguration.id)))).scalar() == 22
    assert (await db_session.execute(select(func.count(ProductGallery.id)))).scalar() == 36

    # Confirm user & transactional tables remain completely untouched
    for model in (Account, UserProfile, Cart, CartItem, Order, OrderProduct, Payment, ReviewRating):
        assert (await db_session.execute(select(func.count()).select_from(model))).scalar() == 0
