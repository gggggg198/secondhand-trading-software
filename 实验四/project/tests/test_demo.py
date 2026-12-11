from concurrent.futures import ThreadPoolExecutor

from whale_market.demo import SAMPLES, seed_catalog
from whale_market.domain import ProductStatus


def test_sample_catalog_import_and_retries(database_url, market):
    existing_seller = market.user("Campus_Demo")
    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(pool.map(seed_catalog, [database_url, database_url]))
    assert sorted(counts) == [0, len(SAMPLES)]

    products = market.request("GET", "/products").json()["items"]
    assert len(products) == len(SAMPLES)
    assert {p["category"] for p in products} == {sample[3] for sample in SAMPLES}
    for product in products:
        assert product["seller_id"] != existing_seller.account.id
        image = market.request("GET", "/images/" + product["image_ids"][0])
        assert (
            image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
        )

    first = products[0]
    market.reserve({"product_id": first["id"], "version": first["version"]})
    assert seed_catalog(database_url) == 0
    assert market.product(first["id"], market.admin)["status"] == ProductStatus.RESERVED
