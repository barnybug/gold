from dataclasses import dataclass
from html.parser import HTMLParser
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


class HTMLFilter(HTMLParser):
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
                case StartTag(_, attrs) if is_ignored(attrs):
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

        # Clean up whitespace
        text = text.strip()
        text = re.sub(r"[\n ]{2,}", "\n", text)
        return text
