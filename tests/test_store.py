from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Product


async def test_home_and_static_pages(client, seed_data):
    r = await client.get("/")
    assert r.status_code == 200
    assert "ThinkPad X1" in r.text
    assert "Solid Computers" in r.text

    for path in ("/about-us/", "/contact-us/", "/terms-and-conditions/", "/privacy-policy/"):
        resp = await client.get(path)
        assert resp.status_code == 200


async def test_store_faceted_filtering_and_htmx(client, seed_data):
    attr_color = seed_data["attr_color"]
    red = seed_data["red"]
    black = seed_data["black"]

    # Matching attribute + price filter via HTMX
    r = await client.get(
        f"/store/?attr_{attr_color.id}={red.id}&min_price=50&max_price=150",
        headers={"HX-Request": "true"},
    )
    assert r.status_code == 200
    assert "<html" not in r.text.lower()
    assert "ThinkPad X1" in r.text

    # Price filter excluding product
    r_empty = await client.get("/store/?min_price=5000", headers={"HX-Request": "true"})
    assert r_empty.status_code == 200
    assert "No result found" in r_empty.text

    # OR within same attribute
    r_or = await client.get(f"/store/?attr_{attr_color.id}={red.id}&attr_{attr_color.id}={black.id}")
    assert r_or.status_code == 200
    assert "ThinkPad X1" in r_or.text


async def test_search_and_soft_delete_hiding(client, db_session: AsyncSession, seed_data):
    r = await client.get("/store/search/?keyword=ThinkPad")
    assert r.status_code == 200
    assert "ThinkPad X1" in r.text

    product: Product = seed_data["product"]
    product.soft_delete()
    await db_session.commit()

    r_after = await client.get("/store/")
    assert "ThinkPad X1" not in r_after.text


async def test_variation_stock_json_and_htmx(client, seed_data):
    product = seed_data["product"]

    r_json = await client.get(
        f"/store/get_variation_stock/?product_id={product.id}&color=Red&specification=256GB"
    )
    assert r_json.status_code == 200
    data = r_json.json()
    assert data["stock"] == 10
    assert data["price"] == "100.00"
    assert "In Stock: 10" in data["message"]

    r_hx = await client.get(
        f"/store/variation-stock-fragment/?product_id={product.id}&color=black&specification=512gb"
    )
    assert r_hx.status_code == 200
    assert "In Stock: 5" in r_hx.text
    assert "LKR 250.00" in r_hx.text
