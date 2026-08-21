from textual import events
from textual.widgets import Static, RichLog
from textual.app import ComposeResult
from rich.text import Text

from html.parser import HTMLParser


class HtmlToRichParser(HTMLParser):
    def __init__(self):
        self._condense_whitespace = False
        self.output = Text()
        self.style_stack = [None]
        self.tags_since_last_style = 0
        self.current_text = ""
        import re

        self.whitespace_regex = re.compile(r"\s+")
        super().__init__()

    def parse_style(self, style_string):
        result = {}
        for item in style_string.split(";"):
            key, _, value = item.partition(":")
            result[key.strip()] = value.strip()

        return result

    def _flush_current_text(self):
        if len(self.current_text):
            output_text = (
                self.whitespace_regex.sub(" ", self.current_text)
                if self._condense_whitespace
                else self.current_text
            )
            self.output.append(
                output_text,
                self.style_stack[-1],
            )
            self.current_text = ""

    def handle_starttag(self, tag, attrs):
        has_style = False
        for attr in attrs:
            if attr[0] == "style":
                self._flush_current_text()
                style = self.parse_style(attr[1])
                self.style_stack.append(style["color"] if "color" in style else None)
                has_style = True

        if not has_style:
            self.tags_since_last_style += 1

    def handle_endtag(self, tag):
        if self.tags_since_last_style == 0:
            self._flush_current_text()
            del self.style_stack[-1]
        else:
            self.tags_since_last_style -= 1

    def handle_data(self, data):
        self.current_text += data

    def finalized_output(self):
        self._flush_current_text()
        return self.output

    def handle_comment(self, data):
        pass


def log_to_rich_text(input: str) -> Text:
    parser = HtmlToRichParser()
    parser.feed(input)

    return parser.finalized_output()


class Console(Static):
    def __init__(self, backend):
        self.backend = backend
        self.prev_focus = None
        super().__init__(id="console")

    def on_key(self, event: events.Key) -> None:
        if event.name == "escape":
            if self.prev_focus:
                self.prev_focus.focus()

    def push_focus(self, prev_focus):
        self.query_one(RichLog).focus()
        self.prev_focus = prev_focus

    def compose(self) -> ComposeResult:
        # markup=False: this widget only ever shows raw Jenkins console
        # output, which is untrusted text that can legitimately contain
        # square brackets (e.g. "[/path/a.json, /other/path/b.json]").
        # With markup enabled, Rich tries to parse those as style tags and
        # raises a MarkupError on anything that doesn't look like a valid
        # tag pair.
        log = RichLog(markup=False, wrap=True, min_width=120, max_lines=None)
        log.border_title = "Console"
        yield log

    def set_title(self, title: str | None = None) -> None:
        self.query_one(RichLog).border_title = f"Console — {title}" if title else "Console"

    def clear(self):
        self.query_one(RichLog).clear()

    def append(self, text: str | Text) -> None:
        if len(text) == 0:
            return
        self.query_one(RichLog).write(text, shrink=True)

    def append_html(self, text: str) -> None:
        self.append(log_to_rich_text(text))
