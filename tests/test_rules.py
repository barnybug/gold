import random
import tomllib
import time

import pytest

from gold.config import Rule
from gold.rules import apply

from helpers import sample_posting


def parse_rule(s: str) -> Rule:
    return Rule(tomllib.loads(s))


truncated_payee = parse_rule(
    r"""
account.parent = ["Assets:Firstdirect", "Assets:Monzo", "Liabilities:Amex"]
payee.regex = "^(.{18})$"
description.regex = "(\\1[a-zA-Z].*)"
set_payee = "\\1"
"""
)

redundant_description = parse_rule(
    r"""
account.parent = ["Assets:Firstdirect", "Assets:Monzo", "Liabilities:Amex"]
description.regex = "(.+)"
payee.regex = ".*\\1"
set_description = ""
"""
)

payee_prefix_description = parse_rule(
    r"""
account.parent = ["Assets:Firstdirect", "Assets:Monzo", "Liabilities:Amex"]
payee.regex = "(.+)"
description.regex = "\\1 (.+)"
set_description = "\\1"
"""
)

council_tax = parse_rule(
    r"""
account.parent = ["Assets:Firstdirect", "Assets:Monzo", "Liabilities:Amex"]
payee.equals = "South Exampletonshire District Council"
description.equals = ""
set_description = "Council Tax"
"""
)

rules = [
    truncated_payee,
    redundant_description,
    payee_prefix_description,
    council_tax,
]


@pytest.mark.parametrize(
    ["input", "expected"],
    [
        (
            ("College of Exampleton", "EXAMPLETON"),
            ("College of Exampleton", ""),
        ),
        (
            ("Aldi", "ALDI EXAMPLETON 123456 EXAMPLETON"),
            ("Aldi", "EXAMPLETON 123456 EXAMPLETON"),
        ),
        (
            ("Sainsbury's", "SAINSBURY'S EXAMPLETON 123"),
            ("Sainsbury's", "EXAMPLETON 123"),
        ),
        (
            ("South Exampletonsh", "South Exampletonshire District Council"),
            (
                "South Exampletonshire District Council",
                "Council Tax",
            ),
        ),
    ],
)
def test_all_rules(input, expected):
    posting = sample_posting(0, payee=input[0], description=input[1])
    result = apply(rules, posting, "Assets:Monzo:Joint")
    assert result.payee == expected[0]
    assert result.description == expected[1]


def test_speed():
    postings = [
        sample_posting(
            0,
            payee=random.randbytes(10).hex(),
            description=random.randbytes(10).hex(),
        )
        for i in range(1000)
    ]
    t1 = time.time()
    for posting in postings:
        result = apply(rules, posting, "Assets:Monzo:Joint")
    t2 = time.time()
    print("%.2fms" % ((t2 - t1) * 1000))
