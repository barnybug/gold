import asyncio
import datetime
import email
import hashlib
import logging
import mailbox
import os
import re
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Annotated, cast

import dateutil.parser
from pydantic import AfterValidator, BaseModel
from rich.pretty import pretty_repr

from .. import config, data, db, models, utils
from ..importers import Importer as BaseImporter
from ..plugins import ml
from . import html


def decimal_fixup(f: float) -> Decimal:
    # For the purposes of the schema these are floats to ensure gpt-3.5 produces valid numbers, actually Decimals
    return Decimal(f).quantize(Decimal("0.01"))


class Item(BaseModel):
    quantity: int
    name: str
    price: Annotated[float, AfterValidator(decimal_fixup)]
    sold_by: str | None


class Payment(BaseModel):
    method: str
    amount: Annotated[float, AfterValidator(decimal_fixup)]


class Order(BaseModel):
    payee: str
    order_id: str
    date: str
    items: list[Item]
    total: Annotated[float, AfterValidator(decimal_fixup)]
    payments: list[Payment] | None
    postage: Annotated[float, AfterValidator(decimal_fixup)] | None


class ParseError(Exception):
    pass


class Model(ml.BaseModel):
    def _rows(self, postings: list[models.Posting]):
        for posting in postings:
            row = self._features(posting)
            yield row, str(posting.account_id)

    def _decode_y(self, y):
        return int(y[0])


class LLMOrderParser:
    """Base for order parsers using an OpenAI-compatible chat completions API.

    Subclasses set `base_url`, `api_key_env` and `model`.
    """

    base_url: str | None = None
    api_key_env: str
    model: str

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
    ) -> None:
        self.base_url = base_url or self.base_url
        self.api_key = api_key or os.environ[self.api_key_env]
        self.model = model or self.model

    async def call(self, prompt: str):
        import openai  # slow to import, and only needed when there are emails to parse

        client = openai.AsyncOpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
        )
        for i in range(3, 0, -1):
            try:
                return await client.beta.chat.completions.parse(
                    model=self.model,
                    messages=[{"role": "user", "content": prompt}],
                    response_format=Order,
                )
            except openai.RateLimitError:
                if i == 1:
                    raise
                await asyncio.sleep(2**i)

        raise

    async def parse(self, date: datetime.datetime, from_address: str, text: str) -> Order:
        logger = logging.getLogger("openai")
        text = text.replace("```", "").strip()
        prompt = f"""
Extract the order from the following email.

Some retailers list a product code and quantity before the item name. Leave these
out of the name, eg "65125 x 1 Gate Bolt" is named "Gate Bolt". Otherwise copy names
in full, exactly as written, including any numbers at the end, eg "Level 1-23-456".

Email:
{text}
"""
        response = await self.call(prompt)
        message = response.choices[0].message
        logger.debug("Response: %s", pretty_repr(message))
        order = cast(Order, message.parsed)
        order.payee = payee(from_address)
        for item in order.items:
            if item.sold_by is None:
                item.sold_by = payee(from_address)
        order.date = date
        logger.debug("Order: %s", order)
        return order


def payee(from_address: str) -> str:
    if "Amazon" in from_address:
        return "Amazon"
    if "screwfix" in from_address:
        return "Screwfix"
    if "ebay" in from_address:
        return "eBay"
    raise ParseError("sender not recognised")


class OpenAIOrderParser(LLMOrderParser):
    api_key_env = "OPENAI_API_KEY"
    model = "gpt-5.6-luna"


class OpenrouterOrderParser(LLMOrderParser):
    base_url = "https://openrouter.ai/api/v1"
    api_key_env = "OPENROUTER_API_KEY"
    model = "openai/gpt-5.6-luna"


class SimpleOrderParser:
    def parse(self, date: datetime.datetime, from_address: str, text: str) -> Order:
        if "Amazon" in from_address:
            return self.parse_amazon_text(text, date)
        if "screwfix" in from_address:
            return self.parse_screwfix_text(text, date)
        if "ebay" in from_address:
            return self.parse_ebay_text(text, date)
        raise ParseError("Sender not recognised")

    @staticmethod
    def parse_amazon_text(text, date):
        items = []
        payments = []

        if "Dispatch Confirmation" in text:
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

            matches = [m for m in re.findall(r"Paid by ([^:]+): (\S+)", payment_text)]
            payments = [Payment(method=a, amount=utils.parse_value(b, "GBP")[0]) for a, b in matches]

            for m in re.finditer(r"(\d+) X (.+)\n(?:\s+Condition: (.+)\n)?Sold by (.+)\n(.+)", items_text):
                quantity, name, condition, sold_by, price = m.groups()
                name = name.strip()
                price, _ = utils.parse_value(price, "GBP")
                item = Item(
                    quantity=int(quantity),
                    name=name.strip(),
                    price=price,
                    sold_by=sold_by,
                )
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
                r"\s+(.+)\n\s+(.+)\n(?:\s+Condition: (.+)\n)?\s+Sold by: (.+)",
                items_text,
            ):
                name, price, condition, sold_by = m.groups()
                price, _ = utils.parse_value(price, "GBP")
                item = Item(quantity=1, name=name.strip(), price=price, sold_by=sold_by)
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

    @staticmethod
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
        for m in re.finditer(r"(\w{5})\sx\s(\d+)\s([^£]+)\s(£[0-9.]+)", items_text, re.DOTALL):
            _, quantity, name, price = m.groups()
            name = name.replace("\n", " ")
            price, _ = utils.parse_value(price, "GBP")
            item = Item(quantity=int(quantity), name=name, price=price, sold_by=None)
            items.append(item)

        return Order(
            payee="Screwfix",
            order_id=order_id,
            date=date,
            items=items,
            total=total,
            payments=None,
        )

    @staticmethod
    def parse_ebay_text(text, date):
        parse = re.search(
            r"View order details\n(?:[^\n]+\n){2}([^\n]+).*?Total: (\S+).*?Order number: ([-\d]+).*?"
            r"Your seller:\n(\w+).*?Postage\n([^\n]+)",
            text,
            re.DOTALL,
        )

        if not parse:
            raise ParseError("Unable to parse ebay body")
        # TODO multiple items
        item_name, total, order_id, seller, postage = parse.groups()
        total, _ = utils.parse_value(total, "GBP")
        items = [Item(quantity=1, name=item_name, price=total, sold_by=seller)]

        if postage != "Free":
            raise ParseError(f"ebay postage not supported: {postage!r}")  # TODO

        matches = [m for m in re.findall(r"Total charged to (.+)\n(\S+)", text)]
        payments = [Payment(method=a, amount=utils.parse_value(b, "GBP")[0]) for a, b in matches]

        return Order(
            payee="eBay",
            order_id=order_id,
            date=date,
            items=items,
            total=total,
            payments=payments,
        )


class Importer(BaseImporter):
    async def run(self, conn: db.Connection, force: bool, debug: bool = False):
        total_stats = utils.ImportStats()

        path = Path(self.icfg.source).expanduser()
        self.logger.debug("Importing '%s'", path)
        if path.stat().st_size == 0:
            self.logger.info("Skipped: no emails")
            self._save_state(refreshed=True)
            return None

        processed_keys: list[int] = []
        with conn.begin() as tx:
            stats = await self.process(tx, path, processed_keys)
        # Only archive once the transaction has committed successfully
        self.archive(path, processed_keys)
        total_stats = stats
        self.logger.info(str(stats))
        self._save_state(refreshed=True)
        return total_stats

    async def process(self, tx: db.Transaction, path: Path, processed_keys: list[int]):
        journal = data.Journal.open(self.cfg)
        entries = []
        model_path = self.cfg.data / "email-classifier.pickle"

        def predict_account(posting: models.Posting):
            model = Model.load_or_train(model_path, tx)  # cached
            if model is None:
                return "Expenses:FIXME"
            account_id = model.predict(posting)
            account = tx.query(models.Account).first(id=account_id)
            if account is None:  # the model may predate a journal rebuild
                self.logger.warning("predicted missing account id %s for %s", account_id, posting)
                return "Expenses:FIXME"
            self.logger.info("predicted: %s for %s", account.name, posting)
            return account.name

        async for key, order in self.get_orders(path):
            if order is not None:
                entries.extend(to_entries(order, predict_account))
            processed_keys.append(key)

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

    async def get_orders(self, path: Path):
        """Yield (key, order) for each parsed email in the mbox.

        Identical duplicate emails are not parsed again: they yield (key, None) if
        the original parsed, so they are archived along with it, and are otherwise
        left in the mbox like the original.
        """
        mbox = mailbox.mbox(path)
        # parser = SimpleOrderParser()
        # parser = OpenAIOrderParser()
        parser = OpenrouterOrderParser()
        parsed_by_digest: dict[bytes, bool] = {}
        for key, message in mbox.iteritems():
            subject = message["Subject"]
            if subject.startswith("="):  # Handle jibberish encoded headers
                subject = email.header.decode_header(subject)[0][0].decode("utf-8")

            digest = hashlib.sha256(message.as_bytes()).digest()
            if digest in parsed_by_digest:
                self.logger.info("Skipping duplicate email: %s", subject)
                if parsed_by_digest[digest]:
                    yield key, None
                continue
            parsed_by_digest[digest] = False

            self.logger.info("Processing email: %s", subject)

            text_by_type = {}
            for part in message.walk():
                if part.get_content_type() not in ("text/plain", "text/html"):
                    continue
                if part.get_content_type() in text_by_type:
                    continue
                text = part.get_payload(decode=True).decode(part.get_content_charset())
                text_by_type[part.get_content_type()] = text

            try:
                if part := text_by_type.get("text/plain"):
                    text = part
                elif raw := text_by_type.get("text/html"):
                    text = html.HTMLFilter.convert_html_to_text(raw, ignore_classes=[""])
                else:
                    raise ParseError("No plain or html text parts")

                date = dateutil.parser.parse(message["Date"])
                order = parser.parse(date, message["From"], text)
                if asyncio.iscoroutine(order):
                    order = await order
                parsed_by_digest[digest] = True
                yield key, order
            except ParseError as ex:
                self.logger.exception("Failed to parse: %r (%s)", subject, ex)

        mbox.close()

    def archive(self, path: Path, processed_keys: list[int]):
        if not (processed_keys and self.icfg.archive and self.icfg.account):
            return
        name = f"{datetime.datetime.now():%Y}.mbox"
        archive_path = self.cfg.documents / self.icfg.account.replace(":", "/") / name
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        mbox = mailbox.mbox(path)
        archive = mailbox.mbox(archive_path, create=True)
        try:
            for key in processed_keys:
                archive.add(mbox[key])
                mbox.remove(key)
            archive.flush()
            mbox.flush()
        finally:
            archive.close()
            mbox.close()
        self.logger.info("Archived %d messages -> %s", len(processed_keys), archive_path)


def to_entries(order: Order, predict_account) -> list[data.AddPostingEntry]:
    if order.payments:
        payments_total = sum(p.amount for p in order.payments)
        if order.total != payments_total:
            logging.warning(
                "Order: %s - payments does not equal total: %s != %s",
                order.order_id,
                payments_total,
                order.total,
            )
        payments = order.payments
    else:
        payments = []

    postage = order.postage
    if postage:
        if len(order.items) == 1:
            # For simplicity, add postage to single item order (eg ebay)
            order.items[0].price += postage
        else:
            item = Item(quantity=1, name="Postage", price=postage, sold_by=None)
            order.items.append(item)

    timestamp = order.date.astimezone(None).replace(tzinfo=None, microsecond=0)
    postings = [
        models.Posting(
            id=None,
            key=data.hash_key(f"{order.payee}/{order.order_id}/{item.name}/{item.price}"),
            timestamp=timestamp,
            account_id=None,
            payee=item.sold_by if item.sold_by else order.payee,
            description=item.name if item.quantity == 1 else f"{item.quantity} x {item.name}",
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
    entries = [data.AddPostingEntry(posting, predict_account(posting), transaction) for posting in postings]

    item_total = sum(item.price for item in order.items)
    if item_total != order.total:
        # discounted
        diff = item_total - order.total
        account = "Expenses:FIXME" if diff.is_signed() else "Equity:Promotions"
        posting = models.Posting(
            id=None,
            key=data.hash_key(f"{order.payee}/{order.order_id}/Promotion"),
            timestamp=timestamp,
            account_id=None,
            payee=order.payee,
            description="Promotion",
            amount=-diff,
            currency="GBP",
            cost_amount=-diff,
            cost_currency="GBP",
            transaction_id=None,
            source_id=None,
        )
        entries.append(data.AddPostingEntry(posting, account, transaction))

    gift_card = next(iter(p for p in payments if p.method == "Gift Card"), None)
    if gift_card:
        posting = models.Posting(
            id=None,
            key=data.hash_key(f"{order.payee}/{order.order_id}/Gift Card"),
            timestamp=timestamp,
            account_id=None,
            payee="Amazon",
            description="Gift Card",
            amount=-gift_card.amount,
            currency="GBP",
            cost_amount=-gift_card.amount,
            cost_currency="GBP",
            transaction_id=None,
            source_id=None,
        )
        entries.append(data.AddPostingEntry(posting, "Assets:Gifts:Amazon", transaction))

    return entries
