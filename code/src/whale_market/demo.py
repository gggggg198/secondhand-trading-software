"""Import a small, published campus catalogue into a local demonstration database."""

from decimal import Decimal
from importlib.resources import files
from secrets import token_hex, token_urlsafe
from uuid import uuid4

from argon2 import PasswordHasher

from .accounts import UsernameTaken, insert_account
from .db import lock_transaction, open_database
from .domain import Product, ProductContent, ProductStatus, utc_now
from .store import AuditEntry, MarketStore, write_audit

DEMO_IMPORT_LOCK = 3
SAMPLES = [
    (
        "books",
        "课程参考书三册",
        "书页完整，两册留有少量铅笔笔记。",
        "书籍",
        "八成新",
        "28.00",
    ),
    (
        "basketball",
        "室内训练篮球",
        "球皮有磨痕，气密良好，体育馆面交可试手感。",
        "运动用品",
        "有明显使用痕迹",
        "32.00",
    ),
    (
        "lamp",
        "可调光阅读台灯",
        "暖白光，灯臂角度可调，附电源线。",
        "生活用品",
        "九成新",
        "39.90",
    ),
    (
        "headphones",
        "折叠式蓝牙耳机",
        "耳垫完好，外壳有细小划痕，可现场试听。",
        "电子产品",
        "八成新",
        "65.00",
    ),
    (
        "bag",
        "校园通勤双肩包",
        "可放笔记本和雨伞，拉链顺畅，底部有使用痕迹。",
        "生活用品",
        "七成新",
        "36.00",
    ),
    (
        "ukulele",
        "入门尤克里里",
        "四弦木质琴身，刚换过弦，适合社团入门练习。",
        "其他",
        "九成新",
        "98.00",
    ),
    (
        "bottle",
        "浅蓝色不锈钢水瓶",
        "旋盖密封良好，瓶底有掉漆，容量约 500 毫升。",
        "生活用品",
        "七成新",
        "16.00",
    ),
    (
        "keyboard",
        "桌面机械键盘",
        "键帽已清洁，支持有线连接，可带电脑试用。",
        "电子产品",
        "九成新",
        "89.00",
    ),
]


def seed_catalog(database_url: str) -> int:
    """Commit the sample seller, photos, listings and import records together."""
    with open_database(database_url) as connection:
        lock_transaction(connection, DEMO_IMPORT_LOCK)
        if connection.execute(
            "SELECT 1 FROM audit_entry WHERE action = 'demo_import' LIMIT 1"
        ).fetchone():
            return 0

        password_hash = PasswordHasher().hash(token_urlsafe(32))
        username = "Campus_Demo"
        while True:
            try:
                seller = insert_account(
                    connection, username, password_hash, is_admin=False
                )
                break
            except UsernameTaken:
                username = "Campus_Demo_" + token_hex(3)

        store = MarketStore(connection)
        photos = files("whale_market").joinpath("demo_photos")
        for slug, title, description, category, condition, price in SAMPLES:
            photo_id = uuid4()
            connection.execute(
                "INSERT INTO uploaded_image (id, owner_id, media_type, content) VALUES (%s, %s, 'image/jpeg', %s)",
                (photo_id, seller.id, photos.joinpath(slug + ".jpg").read_bytes()),
            )
            content = ProductContent(
                title, description, category, condition, Decimal(price), (photo_id,)
            )
            content.validate_submission()
            now = utc_now()
            product = Product(seller.id, now, content)
            store.insert_product(product)
            product.status = ProductStatus.PUBLISHED
            product.published_at = now
            product.approved_digest = content.digest
            store.update_product(product)
            write_audit(
                connection,
                AuditEntry(
                    None,
                    "demo_import",
                    "product",
                    product.id,
                    now,
                    product_id=product.id,
                    after_state=product.status,
                    reason="本机导入的模拟商品",
                ),
            )
    return len(SAMPLES)
