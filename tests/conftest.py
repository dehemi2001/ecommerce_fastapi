import re

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.main import create_app
from app.models import (
    Account,
    Attribute,
    AttributeValue,
    Category,
    Company,
    Product,
    ProductConfiguration,
    UserProfile,
)
from app.security import hash_password
from decimal import Decimal


@pytest.fixture
async def db_session(tmp_path):
    db_file = tmp_path / "test.sqlite3"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    async with session_factory() as session:
        yield session

    await engine.dispose()


@pytest.fixture
async def client(db_session: AsyncSession):
    app = create_app()

    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", follow_redirects=False
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


def extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if match:
        return match.group(1)
    match = re.search(r'"X-CSRFToken":\s*"([^"]+)"', html)
    if match:
        return match.group(1)
    raise AssertionError("CSRF token not found in HTML response")


async def login_client(client: httpx.AsyncClient, email: str, password: str) -> str:
    r = await client.get("/accounts/login/")
    csrf = extract_csrf(r.text)
    resp = await client.post(
        "/accounts/login/",
        data={"csrf_token": csrf, "email": email, "password": password},
    )
    assert resp.status_code == 303
    return csrf


@pytest.fixture
async def seed_data(db_session: AsyncSession):
    company = Company(
        name="Solid Computers",
        email="info@solid.lk",
        phone="+94112223333",
        about_us="<p>About Solid Computers</p>",
    )
    db_session.add(company)

    customer = Account(
        email="customer@example.com",
        username="customer",
        first_name="Test",
        last_name="Customer",
        phone_number="+94771234567",
        password_hash=hash_password("testpass123"),
        is_active=True,
    )
    admin = Account(
        email="admin@example.com",
        username="admin",
        first_name="Super",
        last_name="Admin",
        phone_number="+94770000000",
        password_hash=hash_password("adminpass123"),
        is_active=True,
        is_admin=True,
        is_staff=True,
        is_superadmin=True,
    )
    db_session.add_all([customer, admin])
    await db_session.flush()
    db_session.add_all([UserProfile(user_id=customer.id, city="Colombo", state="Western", country="Sri Lanka"), UserProfile(user_id=admin.id)])

    cat = Category(category_name="Laptops", slug="laptops", description="All laptops")
    db_session.add(cat)
    await db_session.flush()

    attr_color = Attribute(name="Color")
    attr_spec = Attribute(name="Specification")
    db_session.add_all([attr_color, attr_spec])
    await db_session.flush()

    red = AttributeValue(attribute_id=attr_color.id, value="Red")
    black = AttributeValue(attribute_id=attr_color.id, value="Black")
    spec_256 = AttributeValue(attribute_id=attr_spec.id, value="256GB")
    spec_512 = AttributeValue(attribute_id=attr_spec.id, value="512GB")
    db_session.add_all([red, black, spec_256, spec_512])
    await db_session.flush()

    product = Product(
        product_name="ThinkPad X1",
        slug="thinkpad-x1",
        description="Lightweight business laptop",
        images="photos/products/x1.jpg",
        is_available=True,
        category_id=cat.id,
    )
    db_session.add(product)
    await db_session.flush()

    cfg1 = ProductConfiguration(
        product_id=product.id,
        stock=10,
        price=Decimal("100.00"),
        is_active=True,
        configuration_signature=ProductConfiguration.build_signature([red, spec_256]),
    )
    cfg1.attribute_values = [red, spec_256]

    cfg2 = ProductConfiguration(
        product_id=product.id,
        stock=5,
        price=Decimal("250.00"),
        is_active=True,
        configuration_signature=ProductConfiguration.build_signature([black, spec_512]),
    )
    cfg2.attribute_values = [black, spec_512]

    db_session.add_all([cfg1, cfg2])
    await db_session.commit()

    return {
        "company": company,
        "customer": customer,
        "admin": admin,
        "category": cat,
        "product": product,
        "attr_color": attr_color,
        "attr_spec": attr_spec,
        "red": red,
        "black": black,
        "spec_256": spec_256,
        "spec_512": spec_512,
        "cfg1": cfg1,
        "cfg2": cfg2,
    }
