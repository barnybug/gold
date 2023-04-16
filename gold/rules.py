import re

from . import config
from . import models


def match_regex(regex: str, s: str) -> re.Match | None:
    return re.search(regex, s, re.IGNORECASE)


class RuleError(ValueError):
    pass


def apply(
    rules: list[config.Rule], posting: models.Posting, account_name: str
) -> models.Posting:
    for rule in rules:
        posting = apply_rule(rule, posting, account_name)
    return posting


def apply_rule(
    rule: config.Rule, posting: models.Posting, account_name: str
) -> models.Posting:
    previous = None
    for key, right in rule.items():
        if key in ("account", "description", "payee"):
            value = account_name if key == "account" else getattr(posting, key) or ""
            if regex := right.get("regex"):
                if previous:
                    regex = previous.expand(regex)
                previous = match_regex(regex, value)
                if not previous:
                    break
            elif equals := right.get("equals"):
                if value != equals:
                    break
            elif length := right.get("length"):
                if len(value) != length:
                    break
            elif parent := right.get("parent"):
                if all(not account_name.startswith(p + ":") for p in parent):
                    break
        elif key in ("set_description", "set_payee"):
            if previous:
                right = previous.expand(right)
            if key == "set_description":
                posting = posting._replace(description=right)
            else:
                posting = posting._replace(payee=right)
        else:
            raise RuleError(f"{key} not understood")

    return posting
