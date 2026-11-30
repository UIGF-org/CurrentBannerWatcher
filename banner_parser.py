import html
import logging
import re
from dataclasses import dataclass
from typing import Any, Mapping

from bs4 import BeautifulSoup


logger = logging.getLogger(__name__)

_PREFIX_SEPARATOR = r"""(?=$|[\s:"“„«「『：\-–—・])(?:\s*[:：\-–—・])?\s*"""
_NAME_PREFIXES = {
    language: re.compile(rf"^(?:{wording}){_PREFIX_SEPARATOR}", re.IGNORECASE)
    for language, wording in {
        "zh-cn": r"(?:集录|溯光)祈愿",
        "zh-tw": r"(?:集錄|溯光)祈願",
        "en-us": r"(?:Event|Chronicled|Lightrace)\s+Wish",
        "ja": r"イベント祈願|集録祈願|追憶祈願",
        "es": r"Gachapón",
        "fr": r"Vœux",
        "ru": r"Молитва",
        "th": r"การอธิษฐาน",
        "vi": r"Cầu\s+Nguyện",
        "de": r"Gebet",
        "id": r"(?:Event\s+)?Permohonan",
        "pt": r"Oração",
        "it": r"Desiderio",
    }.items()
}
_NAME_SUFFIXES = {
    "zh-cn": re.compile(r"(?<=[」』])\s*(?:(?:集录|溯光)?祈愿)$"),
    "zh-tw": re.compile(r"(?<=[」』])\s*(?:(?:集錄|溯光)?祈願)$"),
    "ko": re.compile(r"(?:\s+|(?<=[」』]))기원$"),
    "tr": re.compile(r"""(?:\s+Etkinli(?:k|ği)|(?<=["”]))\s+Dileği$"""),
}
_OUTER_QUOTES = {'"': '"', "“": "”", "„": "“", "«": "»", "「": "」", "『": "』"}

_DECLARED_WISH_TYPES = {
    "角色活动祈愿": 301,
    "角色活动祈愿-2": 400,
    "武器活动祈愿": 302,
    "集录祈愿": 500,
    # Existing GachaEvent metadata uses the shared Type for Lightrace Wish.
    "溯光祈愿": 500,
}
_WISH_DECLARATION = re.compile(
    r"本祈愿属于[「『“](?P<kind>[^」』”]+)[」』”]"
)
_COLLECTION_TITLE = re.compile(
    r"(?:祈愿[:：]|[」』])\s*(?:集录|溯光)祈愿(?:现已|即将)?开启[！!。]?$"
)
_COLLECTION_INTRO = re.compile(r"本期(?:集录|溯光)祈愿的[^:：※〓]*(?:范围|名单)\s*[:：]")
_ROSTER_LABEL = re.compile(r"(?P<rarity>[45])\s*星\s*(?P<kind>角色|武器)\s*[:：]")
_ITEM_SEPARATOR = re.compile(r"[/／、,，\n]+")
_ROSTER_LABELS = ("5星角色", "5星武器", "4星角色", "4星武器")
_EMPTY_ROSTER_GROUPS = {"无", "-", "—", "暂无"}

_CHARACTER = re.compile(r"([\u3400-\u9fff]+)\s*[（(]\s*[风火水冰雷岩草]\s*[）)]")
_WEAPON = re.compile(r"[·・]\s*([\u3400-\u9fff]+)")

_TIMESTAMP = r"20\d{2}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?"
_RELATIVE_START = r"(?:\d+\.\d+|「[^」]+」)\s*版本\s*更新后"
_WISH_WINDOW = re.compile(
    rf"(?P<start>{_RELATIVE_START}|{_TIMESTAMP})\s*[~～至\-–—－]\s*(?P<end>{_TIMESTAMP})"
)
_WINDOW_HEADING = re.compile(
    r"〓\s*(?:(?:祈愿|活动)时间\s*〓|祈愿介绍\s*〓\s*祈愿时间"
    r"(?:\s*(?:可定轨\s*5\s*星(?:角色|武器)|概率提升(?:角色|武器)[（(][45]星[）)]))*)\s*"
)


@dataclass(frozen=True)
class BannerDetails:
    wish_type: int
    five_star_items: list[str]
    four_star_items: list[str]
    start_time: str
    end_time: str


def _without_outer_quotes(text: str) -> str:
    if len(text) >= 2 and _OUTER_QUOTES.get(text[0]) == text[-1]:
        return text[1:-1].strip()
    return text


def get_banner_name_by_subtitle(subtitle: str, language: str) -> str:
    # <br> separates the kind of wish from the name in Japanese subtitles.
    soup = BeautifulSoup(html.unescape(subtitle), "html.parser")
    for line_break in soup.find_all("br"):
        line_break.replace_with(" ")
    name = re.sub(r"[ \t\r\n]+", " ", soup.get_text()).strip()

    prefix = _NAME_PREFIXES.get(language)
    if prefix:
        name = prefix.sub("", name, count=1).strip()
    suffix = _NAME_SUFFIXES.get(language)
    if suffix:
        name = suffix.sub("", name, count=1).strip()
    return _without_outer_quotes(name)


def _wish_type(title: str, subtitle: str, text: str) -> int | None:
    compact = "".join(text.split())
    declared = _WISH_DECLARATION.search(compact)
    if declared and declared["kind"] in _DECLARED_WISH_TYPES:
        return _DECLARED_WISH_TYPES[declared["kind"]]
    if _COLLECTION_TITLE.search(title) or (
        "可定轨5星" in compact and _COLLECTION_INTRO.search(text)
    ):
        return 500
    if "概率UP" in title:
        if "神铸赋形" in subtitle or "概率提升武器" in compact:
            return 302
        raise ValueError("Unknown wish type for a rate-up announcement")
    return None


def _collection_items(text: str) -> tuple[list[str], list[str]]:
    intro = _COLLECTION_INTRO.search(text)
    roster = text[intro.end():] if intro else text
    labels = list(_ROSTER_LABEL.finditer(roster))
    groups: dict[str, list[str]] = {}
    for index, label in enumerate(labels):
        key = f"{label['rarity']}星{label['kind']}"
        if key in groups:
            raise ValueError(f"Duplicate Chronicled Wish roster section {key}")
        end = labels[index + 1].start() if index + 1 < len(labels) else len(roster)
        items = re.split(r"[※〓]", roster[label.end():end], maxsplit=1)[0].strip()
        if items in _EMPTY_ROSTER_GROUPS:
            groups[key] = []
            continue
        groups[key] = [
            _without_outer_quotes(item.strip())
            for item in _ITEM_SEPARATOR.split(items)
            if item.strip()
        ]
        if not groups[key] or "" in groups[key]:
            raise ValueError(f"Empty Chronicled Wish roster section {key}")

    missing = [key for key in _ROSTER_LABELS if key not in groups]
    if missing:
        raise ValueError(f"Missing Chronicled Wish roster sections: {', '.join(missing)}")
    five_star = list(dict.fromkeys(groups["5星角色"] + groups["5星武器"]))
    four_star = list(dict.fromkeys(groups["4星角色"] + groups["4星武器"]))
    if not five_star or not four_star:
        raise ValueError("Chronicled Wish roster must list five-star and four-star items")
    return five_star, four_star


def _wish_window(soup: BeautifulSoup, text: str) -> tuple[str, str]:
    windows = {
        match.group("start", "end")
        for table in soup.find_all("table")
        if "祈愿时间" in "".join(table.get_text().split())
        for match in _WISH_WINDOW.finditer(table.get_text())
    }
    if not windows:
        heading = _WINDOW_HEADING.search(text)
        match = _WISH_WINDOW.match(text, heading.end()) if heading else None
        if match:
            windows.add(match.group("start", "end"))
    if len(windows) != 1:
        raise ValueError(f"Expected one wish period, found {len(windows)}")

    start, end = windows.pop()
    start = "".join(start.split()) if start.endswith("更新后") else " ".join(start.split())
    return start, " ".join(end.split())


def parse_banner_details(announcement: Mapping[str, Any]) -> BannerDetails | None:
    soup = BeautifulSoup(html.unescape(announcement["content"]), "html.parser")
    # Keep the roster's block and line boundaries without splitting inline markup.
    for line_break in soup.find_all("br"):
        line_break.replace_with("\n")
    for block in soup.find_all(["p", "li", "td", "th"]):
        block.append("\n")
    text = soup.get_text()
    logger.info("[Content] Content text: %s", text)

    try:
        wish_type = _wish_type(announcement["title"], announcement["subtitle"], text)
        if wish_type is None:
            return None

        start, end = _wish_window(soup, text)
        if wish_type == 500:
            five_star, four_star = _collection_items(text)
        else:
            is_weapon = wish_type == 302
            pattern, orange_count, expected_count = (
                (_WEAPON, 2, 7) if is_weapon else (_CHARACTER, 1, 4)
            )
            items = list(dict.fromkeys(pattern.findall(text)))
            if len(items) != expected_count:
                kind = "weapon" if is_weapon else "character"
                raise ValueError(f"{kind} wish must list {expected_count} items, found {len(items)}")
            five_star, four_star = items[:orange_count], items[orange_count:]
    except ValueError as exc:
        raise ValueError(f"Cannot extract wish ann_id={announcement['ann_id']}: {exc}") from exc

    return BannerDetails(wish_type, five_star, four_star, start, end)
