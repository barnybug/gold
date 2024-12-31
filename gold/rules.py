import logging
import re

from . import config, models

logger = logging.getLogger("rules")
logger.setLevel(logging.WARNING)  # rules are noisy!


def match_regex(regex: str, s: str) -> re.Match | None:
    return re.search(regex, s, re.IGNORECASE)


class RuleError(ValueError):
    pass


def apply(rules: list[config.Rule], posting: models.Posting, account_name: str) -> models.Posting:
    logger.debug(
        "Applying rules to payee:%r description:%r account:%r", posting.payee, posting.description, account_name
    )
    for rule in rules:
        posting = apply_rule(rule, posting, account_name)
    return posting


def apply_rule(rule: config.Rule, posting: models.Posting, account_name: str) -> models.Posting:
    previous = None
    for key, right in rule.config.items():
        if key in ("account", "description", "payee"):
            value = account_name if key == "account" else getattr(posting, key) or ""
            if regex := right.get("regex"):
                if previous:
                    regex = previous.expand(regex)
                previous = match_regex(regex, value)
                if not previous:
                    logger.debug("skipped %s: %s regex %r no match %r", rule.name, key, right.get("regex"), value)
                    break
            elif equals := right.get("equals"):
                if value != equals:
                    logger.debug("skipped %s: %s %r != %r", rule.name, key, equals, value)
                    break
            elif length := right.get("length"):
                if len(value) != length:
                    logger.debug("skipped %s: %s length %s != %s", rule.name, key, length, len(value))
                    break
            elif parent := right.get("parent"):
                if not any(account_name == p or account_name.startswith(p + ":") for p in parent):
                    logger.debug("skipped %s: %s not parent to %r", rule.name, parent, account_name)
                    break
        elif key in ("set_description", "set_payee"):
            if previous:
                right = previous.expand(right)
            field = key[4:]
            logger.info("%s set: %s=%r on %s", rule.name, field, right, posting)
            posting = posting._replace(**{field: right})
        else:
            raise RuleError(f"{key} not understood")

    return posting
