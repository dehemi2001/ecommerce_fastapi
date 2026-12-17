"""Idempotent catalog & storefront seed script.

Seeds ONLY storefront/catalog reference data:
  - Company (singleton)
  - Categories
  - Attributes & AttributeValues
  - Products
  - ProductConfigurations (with computed configuration_signature)
  - ProductGallery

Intentionally excludes user and transactional tables (accounts, user_profiles,
carts, cart_items, orders, order_products, payments, review_ratings).
Create admin accounts separately with `python scripts/create_superuser.py`.

Usage:
    python -m app.seed
"""
import asyncio
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models import (
    Attribute,
    AttributeValue,
    Category,
    Company,
    Product,
    ProductConfiguration,
    ProductGallery,
)

COMPANY_DATA = {
    "name": "Solid Computers",
    "description": (
        "Negombo's premier destination for high-end computing hardware and "
        "personalized tech solutions. Excellence in performance and service."
    ),
    "logo": "company/logo.png",
    "cover_image": "company/cover.jpg",
    "address": "444 Puttalam - Colombo Rd, Negombo",
    "email": "solidcomputers@outlook.com",
    "phone": "+94 76 348 9449",
    "open_hours": "Mon - Sat: 9:00 AM - 7:00 PM",
    "facebook_url": "",
    "twitter_url": "",
    "instagram_url": "",
    "about_us": """
<p>
    <strong>Solid Computers</strong> is Negombo's premier destination for high-end computing
    hardware and personalized tech solutions. Since opening our doors, we have been committed
    to delivering excellence in both performance and service.
</p>
<p>
    Our team of passionate technology enthusiasts carefully curates every product we offer,
    ensuring our customers have access to reliable components, the latest hardware, and
    expert guidance for building and upgrading their systems.
</p>
<p>
    Whether you are a gamer, a content creator, a professional, or a first-time buyer, we are
    here to help you find the right solution at the right price. Thank you for choosing
    Solid Computers.
</p>
<h4 class="mt-4">Our Mission</h4>
<p>
    To provide Sri Lankan customers with world-class computing hardware and trustworthy,
    personalized service &mdash; making high-performance technology accessible to everyone.
</p>
""".strip(),
    "terms_conditions": """
<p class="text-muted">
    Welcome to Solid Computers. By accessing or using our website and placing an order,
    you agree to be bound by the following terms and conditions. Please read them carefully.
</p>
<h5 class="mt-4">1. Orders &amp; Pricing</h5>
<p>
    All prices are listed in Sri Lankan Rupees (LKR) unless stated otherwise. We reserve the
    right to refuse or cancel any order at our discretion, including orders with incorrect
    pricing or availability errors.
</p>
<h5 class="mt-4">2. Payment</h5>
<p>
    We accept PayPal and Cash on Delivery (for eligible orders). For PayPal payments,
    LKR amounts are converted to USD at the live exchange rate at the time of checkout.
</p>
<h5 class="mt-4">3. Delivery</h5>
<p>
    Delivery timelines are estimates and are not guaranteed. Risk of loss passes to the
    customer upon delivery. For Cash on Delivery orders, payment is due in full at the time
    of delivery.
</p>
<h5 class="mt-4">4. Returns &amp; Refunds</h5>
<p>
    Products may be returned in their original condition within the period specified at the
    time of purchase. Refunds will be processed using the original payment method where possible.
</p>
<h5 class="mt-4">5. Limitation of Liability</h5>
<p>
    Solid Computers shall not be liable for any indirect, incidental, or consequential damages
    arising from the use of this website or its products.
</p>
""".strip(),
    "privacy_policy": """
<p class="text-muted">
    Your privacy matters to us. This policy describes the information we collect and how we
    use it when you use the Solid Computers website.
</p>
<h5 class="mt-4">1. Information We Collect</h5>
<p>
    We collect information you provide directly, such as your name, email address, phone number,
    shipping address, and order details when you place an order or contact us.
</p>
<h5 class="mt-4">2. How We Use Your Information</h5>
<p>
    We use your information to process orders, deliver products, provide customer support, and
    improve our services. We do not sell your personal information to third parties.
</p>
<h5 class="mt-4">3. Payments</h5>
<p>
    Payments processed through PayPal are handled by PayPal's secure platform. We do not store
    your full payment card details on our servers.
</p>
<h5 class="mt-4">4. Cookies</h5>
<p>
    We use cookies to maintain your session, remember your cart, and understand how our site is
    used. You can disable cookies in your browser, though some features may not function properly.
</p>
<h5 class="mt-4">5. Your Rights</h5>
<p>
    You may request access to, correction of, or deletion of your personal information by
    contacting us at solidcomputers@outlook.com.
</p>
""".strip(),
}

CATEGORIES_DATA = [
    {
        "category_name": "Laptops",
        "slug": "laptops",
        "description": "Laptop Computers",
        "cat_image": "photos/categories/1.jpeg",
    },
    {
        "category_name": "Desktops",
        "slug": "desktops",
        "description": "Desktop Computers",
        "cat_image": "photos/categories/2.jpeg",
    },
    {
        "category_name": "Accessories",
        "slug": "accessories",
        "description": "Accessories",
        "cat_image": "photos/categories/3.jpeg",
    },
]

ATTRIBUTES_DATA: dict[str, list[str]] = {
    "Colour": ["Black", "White", "Silver"],
    "Specification": ["8GB", "16GB", "32GB", "Standard"],
}

PRODUCTS_DATA = [
    {
        "product_name": "Lenovo LOQ",
        "slug": "lenovo-loq",
        "category_slug": "laptops",
        "description": (
            "Focus: Entry-level gaming laptop.\n"
            "Key Specs:\n"
            "Intel/AMD CPUs (e.g., Intel Core i5/i7, AMD Ryzen 5/7).\n"
            "NVIDIA GeForce RTX graphics (e.g., RTX 3050, 4050).\n"
            '15.6" or 16" FHD/QHD displays with high refresh rates.\n'
            "SSD storage, ample RAM.\n"
            "Gaming-centric thermal design."
        ),
        "images": "photos/products/featured1.png",
        "gallery": [
            "store/products/featured1-2.png",
            "store/products/featured1-3.png",
            "store/products/featured1-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "8GB"}, "price": Decimal("295000.00"), "stock": 8},
            {"attrs": {"Colour": "Black", "Specification": "16GB"}, "price": Decimal("335000.00"), "stock": 6},
        ],
    },
    {
        "product_name": "HP Victus",
        "slug": "hp-victus",
        "category_slug": "laptops",
        "description": (
            "Focus: Mainstream gaming and multimedia laptop.\n"
            "Key Specs:\n"
            "Intel/AMD CPUs (e.g., Intel Core i5/i7, AMD Ryzen 5/7).\n"
            "NVIDIA GeForce RTX graphics (e.g., RTX 3050, 4060).\n"
            '15.6" or 16" FHD displays, high refresh rates.\n'
            "SSD storage, expandable RAM.\n"
            "Enhanced audio, modern design."
        ),
        "images": "photos/products/featured2.jpg",
        "gallery": [
            "store/products/featured2-2.png",
            "store/products/featured2-3.png",
            "store/products/featured2-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "16GB"}, "price": Decimal("365000.00"), "stock": 7},
            {"attrs": {"Colour": "Silver", "Specification": "16GB"}, "price": Decimal("375000.00"), "stock": 4},
        ],
    },
    {
        "product_name": "Dell Inspiron 16",
        "slug": "dell-inspiron-16",
        "category_slug": "laptops",
        "description": (
            "Focus: Versatile laptop for everyday tasks and productivity.\n"
            "Key Specs:\n"
            "Intel/AMD CPUs (e.g., Intel Core i5/i7, AMD Ryzen 5/7).\n"
            "Integrated or discrete graphics (e.g., Intel Iris Xe, NVIDIA GeForce MX series).\n"
            '16" FHD+ displays, optional touch.\n'
            "SSD storage, ample RAM.\n"
            "Sleek design, long battery life."
        ),
        "images": "photos/products/featured3.png",
        "gallery": [
            "store/products/featured3-2.png",
            "store/products/featured3-3.png",
            "store/products/featured3-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Silver", "Specification": "8GB"}, "price": Decimal("245000.00"), "stock": 10},
            {"attrs": {"Colour": "Silver", "Specification": "16GB"}, "price": Decimal("285000.00"), "stock": 6},
        ],
    },
    {
        "product_name": "Asus TUF",
        "slug": "asus-tuf",
        "category_slug": "laptops",
        "description": (
            "Focus: Durable and affordable gaming laptops and desktops.\n"
            "Key Specs (Laptops):\n"
            "Intel/AMD CPUs (e.g., Intel Core i5/i7, AMD Ryzen 5/7/9).\n"
            "NVIDIA GeForce RTX graphics (e.g., RTX 3050, 4060, 4070).\n"
            '15.6" or 17.3" FHD/QHD displays, high refresh rates.\n'
            "SSD storage, expandable RAM.\n"
            "MIL-STD-810H military-grade durability.\n"
            "Advanced cooling systems."
        ),
        "images": "photos/products/featured4.png",
        "gallery": [
            "store/products/featured4-2.png",
            "store/products/featured4-3.png",
            "store/products/featured4-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "16GB"}, "price": Decimal("500000.00"), "stock": 5},
            {"attrs": {"Colour": "Black", "Specification": "32GB"}, "price": Decimal("560000.00"), "stock": 3},
        ],
    },
    {
        "product_name": "Asus ExpertCenter",
        "slug": "asus-expertcenter",
        "category_slug": "desktops",
        "description": (
            "Focus: Reliable and secure business desktop.\n"
            "Key Specs:\n"
            "Intel Core i3/i5/i7 CPUs.\n"
            "Integrated or discrete graphics.\n"
            "Various storage options (HDD, SSD).\n"
            "Multiple connectivity ports.\n"
            "Security features, robust build."
        ),
        "images": "photos/products/desktop1.png",
        "gallery": [
            "store/products/desktop1-2.png",
            "store/products/desktop1-3.png",
            "store/products/desktop1-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "8GB"}, "price": Decimal("185000.00"), "stock": 9},
            {"attrs": {"Colour": "Black", "Specification": "16GB"}, "price": Decimal("215000.00"), "stock": 6},
        ],
    },
    {
        "product_name": "Lenovo ThinkCentre",
        "slug": "lenovo-thinkcentre",
        "category_slug": "desktops",
        "description": (
            "Focus: Secure and manageable business desktop.\n"
            "Key Specs:\n"
            "Intel Core i3/i5/i7/i9 CPUs.\n"
            "Integrated or discrete graphics.\n"
            "Various storage options (HDD, SSD).\n"
            "ThinkShield security features.\n"
            "Compact or tower form factors."
        ),
        "images": "photos/products/desktop2.png",
        "gallery": [
            "store/products/desktop2-2.png",
            "store/products/desktop2-3.png",
            "store/products/desktop2-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "8GB"}, "price": Decimal("195000.00"), "stock": 8},
            {"attrs": {"Colour": "Black", "Specification": "16GB"}, "price": Decimal("230000.00"), "stock": 5},
        ],
    },
    {
        "product_name": "Dell PowerEdge T140",
        "slug": "dell-poweredge-t140",
        "category_slug": "desktops",
        "description": (
            "Focus: Small business server for basic workloads.\n"
            "Key Specs:\n"
            "Intel Xeon E-2200 series processors.\n"
            "Up to 64GB DDR4 ECC RAM.\n"
            "Multiple storage bays (HDD, SSD).\n"
            "RAID support.\n"
            "Basic remote management."
        ),
        "images": "photos/products/desktop3.png",
        "gallery": [
            "store/products/desktop3-2.png",
            "store/products/desktop3-3.png",
            "store/products/desktop3-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "16GB"}, "price": Decimal("420000.00"), "stock": 4},
            {"attrs": {"Colour": "Black", "Specification": "32GB"}, "price": Decimal("490000.00"), "stock": 3},
        ],
    },
    {
        "product_name": "Lenovo IdeaCentre AIO 3",
        "slug": "lenovo-ideacentre-aio-3",
        "category_slug": "desktops",
        "description": (
            "Focus: Space-saving all-in-one desktop for home or office.\n"
            "Key Specs:\n"
            "Intel/AMD CPUs (e.g., Intel Core i3/i5, AMD Ryzen 3/5).\n"
            "Integrated graphics.\n"
            '24" or 27" FHD displays.\n'
            "SSD or HDD storage.\n"
            "Integrated webcam, speakers."
        ),
        "images": "photos/products/desktop4.png",
        "gallery": [
            "store/products/desktop4-2.png",
            "store/products/desktop4-3.png",
            "store/products/desktop4-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "8GB"}, "price": Decimal("225000.00"), "stock": 7},
            {"attrs": {"Colour": "White", "Specification": "16GB"}, "price": Decimal("260000.00"), "stock": 5},
        ],
    },
    {
        "product_name": "Mechanical Gaming Keyboard",
        "slug": "keyboard",
        "category_slug": "accessories",
        "description": (
            "Focus: High-performance gaming keyboard.\n"
            "Key Specs:\n"
            "Mechanical switches (e.g., Cherry MX, Kailh, Outemu).\n"
            "RGB backlighting, customizable effects.\n"
            "N-key rollover (NKRO) and anti-ghosting.\n"
            "Programmable macro keys.\n"
            "Durable construction, aluminum frame.\n"
            "Wired or wireless connectivity."
        ),
        "images": "photos/products/accessorie1.png",
        "gallery": [
            "store/products/accessorie1-2.png",
            "store/products/accessorie1-3.png",
            "store/products/accessorie1-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "Standard"}, "price": Decimal("18500.00"), "stock": 15},
            {"attrs": {"Colour": "White", "Specification": "Standard"}, "price": Decimal("19500.00"), "stock": 10},
        ],
    },
    {
        "product_name": "Gaming Mouse",
        "slug": "mouse",
        "category_slug": "accessories",
        "description": (
            "Focus: Precision and speed for gaming.\n"
            "Key Specs:\n"
            "High-DPI optical sensor (e.g., 16,000+ DPI).\n"
            "Adjustable DPI settings.\n"
            "Programmable buttons.\n"
            "RGB lighting.\n"
            "Ergonomic design.\n"
            "Low latency wired or wireless connection."
        ),
        "images": "photos/products/accessorie2.png",
        "gallery": [
            "store/products/accessorie2-2.png",
            "store/products/accessorie2-3.png",
            "store/products/accessorie2-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "Standard"}, "price": Decimal("12500.00"), "stock": 20},
            {"attrs": {"Colour": "White", "Specification": "Standard"}, "price": Decimal("13500.00"), "stock": 12},
        ],
    },
    {
        "product_name": "27-Inch QHD Gaming Monitor",
        "slug": "monitor",
        "category_slug": "accessories",
        "description": (
            "Focus: Immersive and smooth gaming visuals.\n"
            "Key Specs:\n"
            "27-inch QHD (2560x1440) resolution.\n"
            "144Hz refresh rate, 1ms response time.\n"
            "IPS or VA panel.\n"
            "Adaptive-Sync technology (e.g., FreeSync, G-Sync).\n"
            "HDR support.\n"
            "Multiple display inputs (HDMI, DisplayPort)."
        ),
        "images": "photos/products/accessorie3.png",
        "gallery": [
            "store/products/accessorie3-2.png",
            "store/products/accessorie3-3.png",
            "store/products/accessorie3-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "Standard"}, "price": Decimal("95000.00"), "stock": 8},
        ],
    },
    {
        "product_name": "2.1 Multimedia Speakers",
        "slug": "speakers",
        "category_slug": "accessories",
        "description": (
            "Focus: Enhanced audio for multimedia and gaming.\n"
            "Key Specs:\n"
            "2.1 channel configuration (two satellite speakers, one subwoofer).\n"
            "Total power output (e.g., 50W RMS).\n"
            "Frequency response (e.g., 40Hz - 20kHz).\n"
            "Wired or wireless connectivity (Bluetooth).\n"
            "Volume and bass controls.\n"
            "3.5mm audio input, and sometimes optical inputs."
        ),
        "images": "photos/products/accessorie4.png",
        "gallery": [
            "store/products/accessorie4-2.png",
            "store/products/accessorie4-3.png",
            "store/products/accessorie4-4.png",
        ],
        "configurations": [
            {"attrs": {"Colour": "Black", "Specification": "Standard"}, "price": Decimal("24500.00"), "stock": 12},
        ],
    },
]


async def seed_database(db: AsyncSession) -> dict[str, int]:
    counts = {
        "company_created": 0,
        "categories_created": 0,
        "attributes_created": 0,
        "attribute_values_created": 0,
        "products_created": 0,
        "configurations_created": 0,
        "gallery_created": 0,
    }

    # 1. Company singleton
    existing_company = (await db.execute(select(Company).limit(1))).scalar_one_or_none()
    if existing_company is None:
        db.add(Company(**COMPANY_DATA))
        counts["company_created"] += 1

    # 2. Categories
    category_map: dict[str, Category] = {}
    for cat_data in CATEGORIES_DATA:
        cat = (
            await db.execute(select(Category).where(Category.slug == cat_data["slug"]))
        ).scalar_one_or_none()
        if cat is None:
            cat = Category(**cat_data)
            db.add(cat)
            await db.flush()
            counts["categories_created"] += 1
        category_map[cat.slug] = cat

    # 3. Attributes & AttributeValues
    av_map: dict[tuple[str, str], AttributeValue] = {}
    for attr_name, values in ATTRIBUTES_DATA.items():
        attr = (
            await db.execute(select(Attribute).where(Attribute.name == attr_name))
        ).scalar_one_or_none()
        if attr is None:
            attr = Attribute(name=attr_name)
            db.add(attr)
            await db.flush()
            counts["attributes_created"] += 1

        for val in values:
            av = (
                await db.execute(
                    select(AttributeValue).where(
                        AttributeValue.attribute_id == attr.id,
                        AttributeValue.value == val,
                    )
                )
            ).scalar_one_or_none()
            if av is None:
                av = AttributeValue(attribute_id=attr.id, value=val)
                db.add(av)
                await db.flush()
                counts["attribute_values_created"] += 1
            av_map[(attr_name, val)] = av

    # 4. Products, ProductConfigurations & ProductGallery
    for p_data in PRODUCTS_DATA:
        product = (
            await db.execute(select(Product).where(Product.slug == p_data["slug"]))
        ).scalar_one_or_none()
        if product is None:
            product = Product(
                product_name=p_data["product_name"],
                slug=p_data["slug"],
                description=p_data["description"],
                images=p_data["images"],
                is_available=True,
                category_id=category_map[p_data["category_slug"]].id,
            )
            db.add(product)
            await db.flush()
            counts["products_created"] += 1

        # Gallery images
        existing_gallery = set(
            (
                await db.execute(
                    select(ProductGallery.image).where(ProductGallery.product_id == product.id)
                )
            )
            .scalars()
            .all()
        )
        for img_path in p_data["gallery"]:
            if img_path not in existing_gallery:
                db.add(ProductGallery(product_id=product.id, image=img_path))
                counts["gallery_created"] += 1

        # Configurations
        for cfg_data in p_data["configurations"]:
            av_objs = [av_map[(k, v)] for k, v in cfg_data["attrs"].items()]
            sig = ProductConfiguration.build_signature(av_objs)
            existing_cfg = (
                await db.execute(
                    select(ProductConfiguration).where(
                        ProductConfiguration.product_id == product.id,
                        ProductConfiguration.configuration_signature == sig,
                    )
                )
            ).scalar_one_or_none()
            if existing_cfg is None:
                cfg = ProductConfiguration(
                    product_id=product.id,
                    stock=cfg_data["stock"],
                    price=cfg_data["price"],
                    is_active=True,
                    configuration_signature=sig,
                )
                cfg.attribute_values = av_objs
                db.add(cfg)
                counts["configurations_created"] += 1

    await db.commit()
    return counts


async def main() -> None:
    async with AsyncSessionLocal() as db:
        counts = await seed_database(db)
    print("Catalog seed complete:")
    for key, val in counts.items():
        print(f"  {key}: {val}")


if __name__ == "__main__":
    asyncio.run(main())
