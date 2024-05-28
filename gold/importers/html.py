from dataclasses import dataclass
from html.parser import HTMLParser
from itertools import groupby
import re


@dataclass
class StartTag:
    tag: str
    attrs: dict


@dataclass
class EndTag:
    tag: str


@dataclass
class Data:
    value: str


def clean_whitespace(text: str):
    text = text.strip()
    text = text.replace("\u200c", "").replace("\u00a0", " ")
    text = re.sub(r"[\n ]{2,}", "\n", text)
    return text


def clean_duplicate_lines(text: str):
    lines = text.split("\n")
    unique_lines = (key for key, _ in groupby(lines))
    return "\n".join(unique_lines)


class HTMLFilter(HTMLParser):
    IGNORED_TAGS = {"style"}

    def __init__(self, *args, **kwargs):
        self.stream = []
        super().__init__(*args, **kwargs)

    def handle_starttag(self, tag: str, attrs):
        self.stream.append(StartTag(tag.lower(), dict(attrs)))

    def handle_endtag(self, tag):
        self.stream.append(EndTag(tag.lower()))

    def handle_data(self, data):
        self.stream.append(Data(data))

    @classmethod
    def convert_html_to_text(cls, html: str, ignore_classes=()) -> str:
        def is_ignored(attrs):
            if "class" not in attrs:
                return False
            classes = attrs["class"].split()
            return any(c for c in classes if c in ignore_classes)

        def is_ignored_tag(tag):
            return tag in cls.IGNORED_TAGS

        f = cls()
        f.feed(html)
        it = iter(f.stream)
        text = ""
        for entity in it:
            match entity:
                case StartTag("body", _):
                    break

        for entity in it:
            match entity:
                case Data(value):
                    text += value
                case StartTag(tag, attrs) if is_ignored(attrs) or is_ignored_tag(tag):
                    # ignore inner content until closed
                    depth = 1
                    for entity in it:
                        match entity:
                            case StartTag():
                                depth += 1
                            case EndTag():
                                depth -= 1
                                if depth == 0:
                                    break
                case StartTag("p" | "br", _):
                    text += "\n"
                case StartTag("img", attrs) if "alt" in attrs:
                    text += attrs["alt"]
                case EndTag("tr"):
                    text += "\n"
                case EndTag("body"):
                    break

        text = clean_whitespace(text)
        text = clean_duplicate_lines(text)

        return text
