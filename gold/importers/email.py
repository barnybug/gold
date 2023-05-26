import datetime
import email
import mailbox
import uuid
from pathlib import Path
import logging
import re
from dataclasses import dataclass
from decimal import Decimal
from html.parser import HTMLParser


import dateutil.parser

from .. import config
from .. import data
from .. import db
from .. import models
from .. import utils
from ..plugins import ml


class HTMLFilter(HTMLParser):
    def __init__(self, *args, **kwargs):
        self.text = ""
        self.in_body = False
        super().__init__(*args, **kwargs)

    def handle_starttag(self, tag: str, attrs):
        attrs = dict(attrs)
        if tag.lower() == "body":
            self.in_body = True
        elif self.in_body and tag.lower() in ("p", "br"):
            self.text += "\n"
        elif self.in_body and tag.lower() == "img" and attrs.get("alt"):
            self.text += attrs["alt"]

    def handle_endtag(self, tag):
        if tag.lower() == "body":
            self.in_body = False
        elif self.in_body and tag.lower() in ("tr"):
            self.text += "\n"

    def handle_data(self, data):
        if self.in_body:
            self.text += data

    @classmethod
    def convert_html_to_text(cls, html: str) -> str:
        f = cls()
        f.feed(html)
        text = f.text.strip()
        text = re.sub(r"[\n ]{2,}", "\n", text)
        return text


@dataclass
class Order:
    payee: str
    order_id: str
    date: datetime.datetime
    items: list
    total: Decimal
    payments: list


@dataclass
class Item:
    name: str
    price: Decimal
    condition: str
    sold_by: str


class ParseError(Exception):
    pass


class Model(ml.BaseModel):
    def _rows(self, postings: list[models.Posting]):
        for posting in postings:
            row = self._features(posting)
            yield row, str(posting.account_id)


class Importer:
    def __init__(self, cfg: config.Config):
        self.logger = logging.getLogger("email")
        self.cfg = cfg

    def run(self, conn: db.Connection, cfg: config.Importer):
        total_stats = utils.ImportStats()

        path = Path(cfg.source).expanduser()
        self.logger.info("Importing '%s'...", path)
        with conn.begin() as tx:
            stats = self.process(tx, Path(path), cfg)
        total_stats = stats
        return total_stats

    def process(self, tx: db.Transaction, path: Path, icfg: config.Importer):
        journal = data.Journal.open(self.cfg)
        entries = []
        model_path = self.cfg.data / "email.pickle"

        def predict_account(posting: models.Posting):
            model = Model.load_or_train(model_path, tx) # cached
            if model is None:
                return "Expenses:FIXME"
            account_ids = model.predict(posting)
            account = tx.query(models.Account).lookup(id=account_ids[0])
            self.logger.info("predicted: %s for %s", account.name, posting)
            return account.name
        
        for order in self.get_orders(path, icfg):
            entries.extend(to_entries(order, predict_account))

        entries = data.dedup_entries(tx, entries)
        if not entries:
            return utils.ImportStats()

        created = journal.log(
            tx,
            entries,
            description=f"Import of {path}",
            source={"email": str(path)},
        )
        return utils.ImportStats.postings([e.posting for e in entries], created)

        
    def get_orders(self, path: Path, icfg: config.Importer):
        mbox = mailbox.mbox(path)
        processed_keys = []
        for key, message in mbox.iteritems():
            subject = message["Subject"]
            if subject.startswith("="):  # Handle jibberish encoded headers
                subject = email.header.decode_header(subject)[0][0].decode("utf-8")
            self.logger.debug("Processing email: %s", subject)

            def text():
                text_parts = [
                    part
                    for part in message.walk()
                    if part.get_content_type() == "text/plain"
                ]
                if not text_parts:
                    raise ParseError("No plain text parts")
                text_part = text_parts[0]
                return text_part.get_payload(decode=True).decode(
                    text_part.get_content_charset()
                )

            def html():
                html_parts = [
                    part
                    for part in message.walk()
                    if part.get_content_type() == "text/html"
                ]
                if not html_parts:
                    raise ParseError("No plain html parts")
                html_part = html_parts[0]
                html = html_part.get_payload(decode=True).decode(
                    html_part.get_content_charset()
                )
                return HTMLFilter.convert_html_to_text(html)

            try:
                date = dateutil.parser.parse(message["Date"])
                if "Amazon" in subject:
                    order = parse_amazon_text(text(), subject, date)
                    self.logger.debug(
                        "Successfully parsed Amazon order: %s", order.order_id
                    )
                elif "screwfix" in message["From"]:
                    order = parse_screwfix_text(text(), date)
                    self.logger.debug(
                        "Successfully parsed Screwfix order: %s", order.order_id
                    )
                elif "eBay" in message["From"]:
                    order = parse_ebay_text(html(), date)
                    self.logger.debug(
                        "Successfully parsed eBay order: %s", order.order_id
                    )
                else:
                    self.logger.warning("Skipping mail: %r", subject)
                    continue

                processed_keys.append(key)
                yield order
            except ParseError as ex:
                self.logger.exception(
                    "Failed to parse: %r (%s)", message["Subject"], ex
                )

        # archive messages
        if icfg.archive and icfg.account:
            name = f"{datetime.datetime.now():%Y}.mbox"
            archive_path = self.cfg.documents / icfg.account.replace(":", "/") / name
            archive_path.parent.mkdir(parents=True, exist_ok=True)
            archive = mailbox.mbox(archive_path, create=True)
            for key in processed_keys:
                archive.add(mbox[key])
                mbox.remove(key)

            archive.close()
            self.logger.info("Archived %d messages -> %s", len(processed_keys), archive_path)

        mbox.close()


def parse_amazon_text(text, subject, date):
    items = []
    payments = []

    if "dispatched" in subject:
        # Order dispatched email
        parse = re.search(
            r"Order: #([-0-9]+)\n.*Order Total:\s+(\S+)\s+(.*)(?:Your item|=====).*Order summary\n(.+)\n={20,}",
            text,
            re.DOTALL,
        )
        if not parse:
            raise ParseError("Unable to parse amazon dispatched body")
        order_id, total, payment_text, items_text = parse.groups()
        total, _ = utils.parse_value(total, "GBP")

        payments = [m for m in re.findall(r"Paid by ([^:]+): (\S+)", payment_text)]
        payments = [(a, utils.parse_value(b, "GBP")[0]) for a, b in payments]

        for m in re.finditer(
            r"(\d+) X (.+)\n(?:\s+Condition: (.+)\n)?Sold by (.+)\n(.+)", items_text
        ):
            quantity, name, condition, sold_by, price = m.groups()
            name = name.strip()
            if quantity != "1":
                name = f"{quantity} X {name}"
            price, _ = utils.parse_value(price, "GBP")
            item = Item(name.strip(), price, condition, sold_by)
            items.append(item)
    else:
        # Order placed email
        parse = re.search(
            r"Order #([-0-9]+)\n.*Ordered item\(s\):\n(.+)\n\n\s+Order Total:\s+(\S+)",
            text,
            re.DOTALL,
        )
        if not parse:
            raise ParseError("Unable to parse amazon order body")
        order_id, items_text, total = parse.groups()
        total, _ = utils.parse_value(total, "GBP")

        for m in re.finditer(
            r"\s+(.+)\n\s+(.+)\n(?:\s+Condition: (.+)\n)?\s+Sold by: (.+)", items_text
        ):
            name, price, condition, sold_by = m.groups()
            price, _ = utils.parse_value(price, "GBP")
            item = Item(name.strip(), price, condition, sold_by)
            items.append(item)

    if not items:
        raise ParseError("No items parsed")

    return Order(
        payee="Amazon",
        order_id=order_id,
        date=date,
        items=items,
        total=total,
        payments=payments,
    )


def parse_screwfix_text(text, date):
    parse = re.search(
        r"Order number: (\w+).*?(\w{5} x \d.*)\sSub\stotal.+Total\s\(inc.\sVAT\)\s+(\S+)",
        text,
        re.DOTALL,
    )
    if not parse:
        raise ParseError("Unable to parse screwfix body")
    order_id, items_text, total = parse.groups()
    total, _ = utils.parse_value(total, "GBP")

    items = []
    for m in re.finditer(
        r"(\w{5})\sx\s(\d+)\s([^£]+)\s(£[0-9.]+)", items_text, re.DOTALL
    ):
        _, quantity, name, price = m.groups()
        name = name.replace("\n", " ")
        price, _ = utils.parse_value(price, "GBP")
        if quantity != "1":
            name = f"{quantity} x {name}"
        item = Item(name, price, None, None)
        items.append(item)

    return Order(
        payee="Screwfix",
        order_id=order_id,
        date=date,
        items=items,
        total=total,
        payments=None,
    )


def parse_ebay_text(text, date):
    parse = re.search(
        r"View order details\n(?:[^\n]+\n){2}([^\n]+).*?Total: (\S+).*?Order number: ([-\d]+).*?Your seller:\n(\w+).*?Postage\n([^\n]+)",
        text,
        re.DOTALL,
    )

    if not parse:
        raise ParseError("Unable to parse ebay body")
    # TODO multiple items
    item_name, total, order_id, seller, postage = parse.groups()
    total, _ = utils.parse_value(total, "GBP")
    items = [Item(item_name, total, None, seller)]

    if postage != "Free":
        breakpoint()
        pass  # TODO

    payments = [m for m in re.findall(r"Total charged to (.+)\n(\S+)", text)]
    payments = [(a, utils.parse_value(b, "GBP")[0]) for a, b in payments]

    return Order(
        payee="eBay",
        order_id=order_id,
        date=date,
        items=items,
        total=total,
        payments=payments,
    )


def to_entries(order: Order, predict_account) -> list[data.AddPostingEntry]:
    item_total = sum(item.price for item in order.items)
    if order.payments:
        payments_total = sum(p[1] for p in order.payments)
        if order.total != payments_total:
            logging.warning(
                "Order: %s - payments does not equal total: %s != %s",
                order.order_id,
                payments_total,
                order.total,
            )
        payments = dict(order.payments)
    else:
        payments = {}

    timestamp = order.date.astimezone(None).replace(tzinfo=None, microsecond=0)
    postings = [
        models.Posting(
            id=None,
            key=data.hash_key(
                f"{order.payee}/{order.order_id}/{item.name}/{item.price}"
            ),
            timestamp=timestamp,
            account_id=None,
            payee=item.sold_by if item.sold_by else order.payee,
            description=item.name,
            amount=item.price,
            currency="GBP",
            cost_amount=item.price,
            cost_currency="GBP",
            transaction_id=None,
            source_id=None,
        )
        for item in order.items
    ]
    transaction = uuid.uuid4().hex
    entries = [
        data.AddPostingEntry(posting, predict_account(posting), transaction)
        for posting in postings
    ]

    if item_total != order.total:
        # discounted
        diff = item_total - order.total
        account = "Expenses:FIXME" if diff.is_signed() else "Equity:Amazon:Promotion"
        posting = models.Posting(
            id=None,
            key=data.hash_key(f"{order.payee}/{order.order_id}/Promotion"),
            timestamp=timestamp,
            account_id=None,
            payee="Amazon",
            description="Promotion",
            amount=-diff,
            currency="GBP",
            cost_amount=-diff,
            cost_currency="GBP",
            transaction_id=None,
            source_id=None,
        )
        entries.append(data.AddPostingEntry(posting, account, transaction))

    if "Gift Card" in payments:
        posting = models.Posting(
            id=None,
            key=data.hash_key(f"{order.payee}/{order.order_id}/Gift Card"),
            timestamp=timestamp,
            account_id=None,
            payee="Amazon",
            description="Gift Card",
            amount=-payments["Gift Card"],
            currency="GBP",
            cost_amount=-payments["Gift Card"],
            cost_currency="GBP",
            transaction_id=None,
            source_id=None,
        )
        entries.append(
            data.AddPostingEntry(posting, "Assets:Gifts:Amazon", transaction)
        )

    return entries


def create(cfg: config.Config):
    return Importer(cfg)
