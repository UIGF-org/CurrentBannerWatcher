import os
import re
import json
import logging
import sys
from pathlib import Path
from urllib.parse import urlencode

from announcement_client import (
    ANNOUNCEMENT_URL,
    AnnouncementSnapshot,
    announcement_params,
    fetch_announcement_snapshot,
)
from banner_constants import TARGET_LANGUAGES
from banner_parser import get_banner_name_by_subtitle, parse_banner_details
from banner_schedule import (
    BannerScheduleResolutionError,
    parse_banner_timestamp,
    resolve_absolute_banner_version,
    resolve_relative_banner_start,
)
from push import create_banner, validate_run_mode
from BannerMeta import BannerMeta
from colorama import Fore, Back, Style
from http_client import HttpClient, get_default_http_client
from logging_config import configure_logging


logger = logging.getLogger(__name__)

RUN_MODE = os.getenv("run_mode", "production")

CHINESE_VERSION_MAP = {
    "「月之一」": "6.0",
    "「月之二」": "6.1",
    "「月之三」": "6.2",
    "「月之四」": "6.3",
    "「月之五」": "6.4",
    "「月之六」": "6.5",
    "「月之七」": "6.6",
    "「月之八」": "6.7",
    "「月之九」": "6.8"
}
# Global counter for announcement separator
ANNOUNCEMENT_COUNT = 1

def print_separator():
    global ANNOUNCEMENT_COUNT
    separator = f"\n{Fore.WHITE}{Back.BLACK}╔══════════════════ Announcement {ANNOUNCEMENT_COUNT} ══════════════════╗{Style.RESET_ALL}"
    logger.info("%s", separator)
    ANNOUNCEMENT_COUNT += 1

def convert_chinese_version(version_text):
    """Convert Chinese version format to numeric version"""
    logger.debug("%s[Conversion] Converting Chinese version: %s", Fore.LIGHTYELLOW_EX, version_text)
    for chinese_ver, numeric_ver in CHINESE_VERSION_MAP.items():
        if chinese_ver in version_text:
            return numeric_ver
    return version_text  # Return original if no match found


def _escape_workflow_command_property(value: str) -> str:
    return (
        value.replace("%", "%25")
        .replace("\r", "%0D")
        .replace("\n", "%0A")
        .replace(":", "%3A")
        .replace(",", "%2C")
    )


def _escape_workflow_command_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def emit_github_actions_warning(title: str, message: str) -> None:
    """Create a warning annotation when running inside GitHub Actions."""
    if os.getenv("GITHUB_ACTIONS", "").lower() != "true":
        return
    sys.stdout.write(
        f"::warning title={_escape_workflow_command_property(title)}::"
        f"{_escape_workflow_command_data(message)}\n"
    )
    sys.stdout.flush()


def get_item_id_by_name(name: str, client: HttpClient | None = None) -> int:
    http_client = client or get_default_http_client()
    url = "https://api.uigf.org/translate/"
    body = {
        "lang": "zh-cn",
        "type": "normal",
        "game": "genshin",
        "item_name": name
    }
    response = http_client.post_json(
        url,
        body=body,
        context=f"Failed to query UIGF item id name={name}",
        retry=True,
    )
    logger.debug("%s[API] UIGF API result: %s -> %s", Fore.BLUE, name, response.payload)
    item_id = response.payload.get("item_id")
    if type(item_id) is not int or item_id <= 0:
        raise ValueError(
            f"UIGF item lookup returned invalid item_id name={name}: {item_id!r}"
        )
    return item_id


def resolve_item_ids(
    names: list[str],
    cache: dict[str, int],
    client: HttpClient,
) -> list[int]:
    resolved: list[int] = []
    for name in names:
        if name not in cache:
            cache[name] = get_item_id_by_name(name, client)
        resolved.append(cache[name])
    return resolved


def announcement_to_banner_meta(
    chs_ann: dict,
    all_announcements: list,
    snapshot: AnnouncementSnapshot,
    item_id_cache: dict[str, int] | None = None,
    client: HttpClient | None = None,
) -> list[BannerMeta] | None:
    """Read the Chinese wish announcement and localize it for every language."""
    print_separator()
    details = parse_banner_details(chs_ann)
    if details is None:
        logger.info("%s[Content] Not a banner announcement: %s", Fore.LIGHTYELLOW_EX, chs_ann["subtitle"])
        return None

    announcement_id = chs_ann["ann_id"]
    banner_name = get_banner_name_by_subtitle(chs_ann["subtitle"], "zh-cn")
    if not banner_name:
        raise ValueError(f"Missing Chinese wish name ann_id={announcement_id}")

    start_time = details.start_time
    try:
        if start_time.endswith("版本更新后"):
            order = 1
            version_text = start_time.removesuffix("版本更新后")
            version = convert_chinese_version(version_text)
            if not re.fullmatch(r"\d+\.\d+", version):
                raise BannerScheduleResolutionError(f"Unknown wish version {version_text!r}")
            resolution = resolve_relative_banner_start(
                version_text=version_text,
                numeric_version=version,
                announcements=all_announcements,
                chinese_version_map=CHINESE_VERSION_MAP,
            )
            start_time = resolution.start_time
            for evidence in resolution.evidence:
                logger.info(
                    "[Patch Note] Schedule evidence: type=%s ann_id=%s subtitle=%s start_time=%s",
                    evidence.source_type,
                    evidence.announcement_id,
                    evidence.subtitle,
                    evidence.start_time,
                )
        else:
            order = 2
            version = resolve_absolute_banner_version(
                start_time=start_time,
                announcements=all_announcements,
                chinese_version_map=CHINESE_VERSION_MAP,
            )
        if parse_banner_timestamp(details.end_time) <= parse_banner_timestamp(start_time):
            raise BannerScheduleResolutionError(f"Wish end {details.end_time} must follow {start_time}")
    except BannerScheduleResolutionError as exc:
        raise BannerScheduleResolutionError(f"Cannot resolve wish ann_id={announcement_id}: {exc}") from exc

    http_client = client or get_default_http_client()
    item_ids = item_id_cache if item_id_cache is not None else {}
    banner_image_url = chs_ann.get("banner") or ""
    banner_meta = BannerMeta(
        lang="zh-cn",
        ann_id=announcement_id,
        version=version,
        order=order,
        name=banner_name,
        uigf_banner_type=details.wish_type,
        banner_image_url=banner_image_url,
        banner_image_url_backup=banner_image_url,
        start_time=start_time,
        end_time=details.end_time,
        up_orange_list=resolve_item_ids(details.five_star_items, item_ids, http_client),
        up_purple_list=resolve_item_ids(details.four_star_items, item_ids, http_client),
    )
    logger.info("\n%s[BannerMeta] %s", Fore.LIGHTGREEN_EX, banner_meta.model_dump_json())
    return localize_banner_meta(banner_meta, snapshot)


def localize_banner_meta(
    chinese_meta: BannerMeta,
    snapshot: AnnouncementSnapshot,
) -> list[BannerMeta]:
    """Build every locale from a Chinese banner, falling back when localization lags."""
    banner_meta_list = [chinese_meta]
    for language in TARGET_LANGUAGES:
        localized_meta = chinese_meta.model_copy()
        localized_meta.lang = language
        matched_announcement = snapshot.by_id[language].get(chinese_meta.ann_id, {})
        subtitle = matched_announcement.get("subtitle")
        image = matched_announcement.get("banner")
        name = get_banner_name_by_subtitle(subtitle, language) if isinstance(subtitle, str) else ""
        image_url = image.strip() if isinstance(image, str) else ""
        if not name or not image_url:
            logger.warning(
                "Incomplete localized banner announcement language=%s ann_id=%s; "
                "falling back to zh-cn for missing fields",
                language,
                chinese_meta.ann_id,
            )
        localized_meta.name = name or chinese_meta.name
        localized_meta.banner_image_url = image_url or chinese_meta.banner_image_url
        logger.info(
            "%s[BannerMeta] %s",
            Fore.LIGHTGREEN_EX,
            localized_meta.model_dump_json(),
        )
        banner_meta_list.append(localized_meta)

    return banner_meta_list


def _write_archive_file(path: Path, content: str, *, language: str, announcement_id: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError:
        logger.exception(
            "Failed to archive announcement language=%s ann_id=%s path=%s",
            language,
            announcement_id,
            path,
        )
        raise


def archive_announcement(ann: dict, snapshot: AnnouncementSnapshot) -> None:
    announcement_id = ann["ann_id"]
    announcement_dir = Path("ann_archive") / str(announcement_id)
    _write_archive_file(
        announcement_dir / "zh-cn.txt",
        ann["content"],
        language="zh-cn",
        announcement_id=announcement_id,
    )

    for language in TARGET_LANGUAGES:
        localized = snapshot.by_id[language].get(announcement_id)
        if localized is None:
            logger.warning(
                "Missing archive announcement language=%s ann_id=%s",
                language,
                announcement_id,
            )
            continue
        _write_archive_file(
            announcement_dir / f"{language}.txt",
            localized["content"],
            language=language,
            announcement_id=announcement_id,
        )


def update_banner_announcement_list(
    announcement_ids: list[int],
    path: Path = Path("ann_archive/banner_ann_list.txt"),
) -> None:
    try:
        existing_ids = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        ordered_ids: list[str] = []
        seen: set[str] = set()
        for announcement_id in [*existing_ids, *(str(value) for value in announcement_ids)]:
            normalized_id = announcement_id.strip()
            if normalized_id and normalized_id not in seen:
                seen.add(normalized_id)
                ordered_ids.append(normalized_id)

        serialized = "".join(f"{announcement_id}\n" for announcement_id in ordered_ids)
        if path.exists() and path.read_text(encoding="utf-8") == serialized:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(serialized, encoding="utf-8")
    except OSError:
        logger.exception("Failed to update banner announcement list path=%s", path)
        raise


def refresh_all_banner_data(client: HttpClient | None = None) -> None:
    http_client = client or get_default_http_client()
    return_result = {}
    item_id_cache: dict[str, int] = {}
    banner_announcement_ids: list[int] = []
    url = f"{ANNOUNCEMENT_URL}?{urlencode(announcement_params('zh-cn'))}"
    logger.info("%s[HTTP] zh-cn URL: %s\n", Fore.YELLOW, url)
    snapshot = fetch_announcement_snapshot(http_client)
    banner_data = snapshot.ordered["zh-cn"]
    for ann in banner_data:
        # Archive each announcement's raw content
        archive_announcement(ann, snapshot)
        this_banner_data = announcement_to_banner_meta(
            ann,
            banner_data,
            snapshot,
            item_id_cache,
            http_client,
        )
        if this_banner_data is None:
            continue
        else:
            banner_announcement_ids.append(ann["ann_id"])
            this_banner_dict = {}
            this_banner_ann_id = this_banner_data[0].ann_id

            this_banner_dict["UpOrangeList"] = this_banner_data[0].up_orange_list
            this_banner_dict["UpPurpleList"] = this_banner_data[0].up_purple_list
            this_banner_dict["UIGF_pool_type"] = this_banner_data[0].uigf_banner_type
            this_banner_dict["start_time"] = this_banner_data[0].start_time
            this_banner_dict["end_time"] = this_banner_data[0].end_time
            this_banner_dict["version_number"] = this_banner_data[0].version
            this_banner_dict["order_number"] = this_banner_data[0].order
            for lang_banner in this_banner_data:
                this_banner_dict[lang_banner.lang] = {
                    "banner_name": lang_banner.name,
                    "banner_image": lang_banner.banner_image_url
                }
            return_result[this_banner_ann_id] = this_banner_dict
    if not return_result:
        raise ValueError("No banner announcements were extracted")

    try:
        Path("banner-data.json").write_text(
            json.dumps(return_result, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        update_banner_announcement_list(banner_announcement_ids)
    except OSError:
        logger.exception("Failed to write generated banner data")
        raise
    logger.info("%s[Finish] Done\n", Fore.LIGHTGREEN_EX)


def run() -> None:
    configure_logging()
    run_mode = validate_run_mode(RUN_MODE)
    logger.info(
        "%s%s======== Starting Banner Data Collection ========%s\n",
        Back.WHITE,
        Fore.BLACK,
        Style.RESET_ALL,
    )
    shared_http_client = get_default_http_client()
    try:
        refresh_all_banner_data(shared_http_client)
    except BannerScheduleResolutionError as exc:
        message = (
            f"{exc}. Existing banner-data.json and post-data.json were preserved; "
            "no banner publication request was sent."
        )
        logger.warning("Banner publication skipped: %s", message)
        emit_github_actions_warning("Banner publication skipped", message)
        return
    create_banner(run_mode, client=shared_http_client)


if __name__ == "__main__":
    try:
        run()
    except Exception:
        logger.exception("Banner data collection failed")
        raise
