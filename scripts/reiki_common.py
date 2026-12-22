from __future__ import annotations

import re
from html.parser import HTMLParser

MENU_URL = "https://www.city.higashimatsushima.miyagi.jp/reiki/reiki_menu.html"
USER_AGENT = "higashimatsushima-reiki-mcp/0.2 (+daily public-page change check)"

# Single source of truth for the dataset attribution (DESIGN amendment A1):
# the in-repo data layer manifest header and the published Pages API
# meta.json both carry this block. The source URL reuses MENU_URL, the
# repo's own constant for the reiki top page.
DATASET_ATTRIBUTION = {
    "source_name": "東松島市例規集",
    "source_url": MENU_URL,
    "copyright_note": "条文等のテキストは著作権法第13条の対象資料です。",
    "authoritative_text_note": "最新かつ正本の条文は、東松島市の例規集（公式サイト）です。",
    "processing_note": "本データ（解析済みJSON）は、東松島市例規集の公開HTMLを機械的に解析し、加工して作成したものです。",
}

_WS_RE = re.compile(r"\s+")


def clean_text(value: str) -> str:
    value = value.replace("\u3000", " ").replace("\xa0", " ")
    return _WS_RE.sub(" ", value).strip()


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style"}:
            self._skip += 1
        if tag.lower() in {"br", "p", "div", "tr", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style"} and self._skip:
            self._skip -= 1
        if tag.lower() in {"p", "div", "tr", "li"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = TextExtractor()
    parser.feed(html)
    lines = [clean_text(line) for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line)
