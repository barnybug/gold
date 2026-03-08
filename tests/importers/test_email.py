import asyncio
import datetime
from decimal import Decimal
from pathlib import Path

from gold.importers.email import Item, OpenAIOrderParser, OpenrouterOrderParser, Order, Payment


def parse(from_address, text) -> Order:
    parser = OpenAIOrderParser()
    # parser = SimpleOrderParser()
    # parser = OpenrouterOrderParser()
    order = parser.parse(datetime.datetime(2023, 1, 1), from_address, text)
    order = asyncio.run(order)
    return order


def test_amazon_parsing1():
    text = (Path(__file__).parent / "amazon_dispatched1.txt").read_text()
    order = parse("Amazon", text)
    assert order
    assert order.order_id == "204-0000000-0000001"
    item = Item(
        quantity=1,
        name="Makita DUB185Z 18V Li-ion LXT Blower - Batteries and Charger Not Included",
        price=Decimal("46.20"),
        sold_by="Amazon EU S.a.r.L.",
    )
    assert order.items == [item]


def test_amazon_parsing2():
    text = (Path(__file__).parent / "amazon_dispatched2.txt").read_text()
    order = parse("Amazon", text)
    assert order
    assert order.order_id == "202-0000000-0000002"
    item = Item(
        quantity=1,
        name="STANLEY FATMAX XTREME Torpedo Level Heavy Duty Aluminium Body and Magnetic Base Including 3 Reversible "
        "Vials 0-43-609",
        price=Decimal("13.59"),
        sold_by="Amazon EU S.a.r.L.",
    )
    assert order.items == [item]


def test_amazon_parsing3():
    text = (Path(__file__).parent / "amazon_dispatched3.txt").read_text()
    order = parse("Amazon", text)
    assert order
    assert order.order_id == "202-0000000-0000003"
    item = Item(
        quantity=1,
        name="kwmobile 5x RJ45 Network Socket (1 Port) Kit - Shielded Surface Mounted Single Wall Socket with CAT6A "
        "Ethernet LAN Cable Port and 5x Keystone Module",
        price=Decimal("13.99"),
        sold_by="KW-Commerce",
    )
    assert order.items == [item]
    assert order.payments == [
        Payment(method="Gift card", amount=Decimal("2.00")),
        Payment(method="Amex", amount=Decimal("11.99")),
    ]


def test_screwfix_parsing1():
    text = (Path(__file__).parent / "screwfix1.txt").read_text()
    order = parse("screwfix", text)
    assert order
    assert order.order_id == "A10000000001"
    item = Item(
        quantity=1,
        name="Stormguard Extra Thick Weatherstrip White 3.5m 2 Pack",
        price=Decimal("6.99"),
        sold_by="Screwfix",
    )
    assert order.items == [item]


def test_screwfix_parsing2():
    text = (Path(__file__).parent / "screwfix2.txt").read_text()
    order = parse("screwfix", text)
    assert order
    assert order.order_id == "A10000000002"
    item1 = Item(quantity=1, name="Wago Junction Box", price=Decimal("3.61"), sold_by="Screwfix")
    item2 = Item(quantity=1, name="Wago Multi-Purpose Junction Box", price=Decimal("2.33"), sold_by="Screwfix")
    item3 = Item(
        quantity=1,
        name="Prysmian 6242Y Grey 1mm² Twin & Earth Cable 25m Coil",
        price=Decimal("15.53"),
        sold_by="Screwfix",
    )
    item4 = Item(quantity=2, name="Diall Loft Storage Stilts 210mm 12 Pack", price=Decimal("42.98"), sold_by="Screwfix")

    assert order.items == [item1, item2, item3, item4]


def test_screwfix_parsing3():
    text = (Path(__file__).parent / "screwfix3.txt").read_text()
    order = parse("screwfix", text)
    assert order
    assert order.order_id == "A9000000003"
    item = Item(quantity=1, name="Brenton Gate Bolt Black 129mm", price=Decimal("2.96"), sold_by="Screwfix")
    assert order.items[0] == item


def test_screwfix_parsing4():
    text = (Path(__file__).parent / "screwfix4.txt").read_text()
    order = parse("screwfix", text)
    assert order
    assert order.order_id == "A9000000004"
    item1 = Item(
        quantity=1,
        name="Extra Wide Carpet Cover Door Strip Gold Effect 0.9m x 61mm",
        price=Decimal("6.29"),
        sold_by="Screwfix",
    )
    item2 = Item(
        quantity=1,
        name="Carpet Cover Door Strip Gold Effect 0.9m x 36mm",
        price=Decimal("5.49"),
        sold_by="Screwfix",
    )
    assert order.items == [item1, item2]


def test_screwfix_parsing5():
    text = (Path(__file__).parent / "screwfix5.txt").read_text()
    order = parse("screwfix", text)
    assert order
    assert order.order_id == "A7000000005"
    item = Item(
        quantity=1,
        name="Swirl Bathroom Basin Tap Reviver Kit",
        price=Decimal("11.98"),
        sold_by="Screwfix",
    )
    assert order.items == [item]


def test_ebay_parsing1():
    text = (Path(__file__).parent / "ebay.txt").read_text()
    order = parse("ebay", text)
    assert order
    assert order.order_id == "04-00000-00001"
    item = Item(
        quantity=1,
        name="WAGO 221-2411 Slim Inline Reusable Electrical Wire Block Cable Connector Compact",
        price=Decimal("5.25"),
        sold_by="exampleseller",
    )
    assert order.items == [item]


def test_ebay_parsing2():
    text = (Path(__file__).parent / "ebay2.txt").read_text()
    order = parse("ebay", text)
    assert order
    assert order.order_id == "08-00000-00002"
    item = Item(
        quantity=1,
        name="Top Trumps Star Wars Starships 2006 Complete Deck",
        price=Decimal("2.00"),
        sold_by="exampleseller-22",
    )
    assert order.items == [item]
