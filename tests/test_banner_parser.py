import json
from pathlib import Path

import pytest

import main
from announcement_client import AnnouncementSnapshot
from banner_constants import LANGUAGES
from banner_parser import get_banner_name_by_subtitle, parse_banner_details
from banner_transform import transform_banner_data
from http_client import JsonHttpResponse


ARCHIVE = Path(__file__).parents[1] / "ann_archive"


@pytest.mark.parametrize(
    ("language", "subtitle", "name"),
    [
        ("en-us", 'Event Wish "Ancient Flame Ablaze"', "Ancient Flame Ablaze"),
        ("en-us", "Event Wish - Ambrosial Essence", "Ambrosial Essence"),
        ("en-us", 'Chronicled Wish – “The "Ancient" Flame”', 'The "Ancient" Flame'),
        ("id", 'Permohonan "Balada Angin Fajar"', "Balada Angin Fajar"),
        ("id", 'Event Permohonan "Harmoni Kelimpahan"', "Harmoni Kelimpahan"),
        ("ja", "集録祈願<br>「炎天に刻む名」", "炎天に刻む名"),
        ("ja", "追憶祈願&lt;br /&gt;「空に輝く星のお告げ」", "空に輝く星のお告げ"),
        ("tr", '"Bereketin Ahengi" Etkinlik Dileği', "Bereketin Ahengi"),
        ("tr", '"İlahi Çağrı" Etkinliği Dileği', "İlahi Çağrı"),
        ("tr", '"Yeşim ve Taşın Hatırası" Dileği', "Yeşim ve Taşın Hatırası"),
        ("zh-cn", "「<b>炎天</b>铸名」祈愿", "炎天铸名"),
        ("zh-tw", "集錄祈願「炎天鑄名」", "炎天鑄名"),
        ("fr", "Vœux «&nbsp;Le vent d’antan&nbsp;»", "Le vent d’antan"),
        ("es", "Gachapón «Encarnación divina»", "Encarnación divina"),
        ("id", "Di Balik Permohonan", "Di Balik Permohonan"),
        ("en-us", "Ode to the Dawn Breeze", "Ode to the Dawn Breeze"),
    ],
)
def test_wish_name_removes_only_its_localized_announcement_format(language, subtitle, name):
    assert get_banner_name_by_subtitle(subtitle, language) == name


def archived_announcement(ann_id: int, subtitle: str, title: str = "") -> dict:
    return {
        "ann_id": ann_id,
        "title": title,
        "subtitle": subtitle,
        "banner": f"https://sdk.hoyoverse.com/upload/{ann_id}.jpg",
        "content": (ARCHIVE / str(ann_id) / "zh-cn.txt").read_text(encoding="utf-8"),
    }


@pytest.mark.parametrize(
    ("ann_id", "start", "five_star_count", "four_star_count"),
    [
        (21279, "「月之一」版本更新后", 12, 28),
        (21613, "「月之五」版本更新后", 16, 35),
        (21644, "2026/04/28 18:00", 10, 26),
        (21748, "「月之八」版本更新后", 10, 68),
        (21983, "2026/11/24 18:00", 10, 27),
    ],
)
def test_archived_collection_wishes_provide_complete_rosters(ann_id, start, five_star_count, four_star_count):
    details = parse_banner_details(archived_announcement(ann_id, "归档祈愿"))

    assert details.wish_type == 500
    assert details.start_time == start
    assert len(details.five_star_items) == five_star_count
    assert len(details.four_star_items) == four_star_count


def test_collection_wish_accepts_a_time_heading_and_formatted_roster():
    announcement = {
        "ann_id": 42,
        "title": "「辉天的星告」溯光祈愿现已开启",
        "subtitle": "「辉天的星告」祈愿",
        "content": """
            <p>〓祈愿时间〓</p>
            <p>&lt;t class="t_lc"&gt;2026/07/01 06:00&lt;/t&gt;
               ～ <t class="t_lc">2026/07/21 17:59</t></p>
            <p>4 星 武器: 弓藏、祭礼弓</p>
            <p>5 星 角色：梦见月瑞希<br>莱欧斯利／梦见月瑞希</p>
            <p>5星武器：金流<b>监督</b></p>
            <p>4星角色：无</p>
            <p>※ 保底规则说明。</p>
        """,
    }
    details = parse_banner_details(announcement)

    assert details.wish_type == 500
    assert (details.start_time, details.end_time) == ("2026/07/01 06:00", "2026/07/21 17:59")
    assert details.five_star_items == ["梦见月瑞希", "莱欧斯利", "金流监督"]
    assert details.four_star_items == ["弓藏", "祭礼弓"]


class ItemLookup:
    def __init__(self):
        self.ids = {}

    def post_json(self, url, *, body, context, retry):
        name = body["item_name"]
        item_id = self.ids.setdefault(name, len(self.ids) + 1)
        return JsonHttpResponse(payload={"item_id": item_id}, status_code=200, text="{}")


def snapshot_for(announcements: list[dict]) -> AnnouncementSnapshot:
    return AnnouncementSnapshot(
        ordered={"zh-cn": announcements},
        by_id={
            language: {row["ann_id"]: row for row in announcements}
            for language in LANGUAGES
        },
    )


def test_collection_and_lightrace_wishes_reach_all_locale_payloads(tmp_path, monkeypatch):
    rows = [
        archived_announcement(22014, "7.2版本更新说明"),
        archived_announcement(21779, "「月之八」版本更新维护预告"),
        archived_announcement(21676, "「月之六」版本更新说明"),
        archived_announcement(21644, "「露景涓然」祈愿"),
        archived_announcement(21748, "「辉天的星告」祈愿"),
    ]
    snapshot = snapshot_for(rows)
    for ann_id, subtitle in (
        (21644, 'Event Wish "Dewlit Tranquility"'),
        (21748, 'Lightrace Wish "Heavenlit Prophecy"'),
    ):
        source = snapshot.by_id["en-us"][ann_id]
        snapshot.by_id["en-us"][ann_id] = {**source, "subtitle": subtitle}
    monkeypatch.setattr(main, "fetch_announcement_snapshot", lambda client: snapshot)
    monkeypatch.chdir(tmp_path)
    client = ItemLookup()

    main.refresh_all_banner_data(client)
    data = json.loads(Path("banner-data.json").read_text(encoding="utf-8"))
    post = transform_banner_data(data)

    assert list(data) == ["21644", "21748"]
    assert list(post) == list(LANGUAGES)
    assert [payload[0]["Name"] for payload in post["en-us"]] == [
        "Dewlit Tranquility", "Heavenlit Prophecy",
    ]
    for payload in post.values():
        first, second = [row[0] for row in payload]
        assert (first["Type"], first["Version"], first["Order"], first["From"]) == (
            500, "6.5", 2, "2026-04-28T18:00",
        )
        assert (second["Type"], second["Version"], second["Order"], second["From"]) == (
            500, "6.7", 1, "2026-07-01T06:00",
        )
        assert first["UpOrangeList"][0] == client.ids["艾梅莉埃"]
        assert len(first["UpPurpleList"]) == 26
        assert second["UpOrangeList"][-1] == client.ids["天空之刃"]
        assert len(second["UpPurpleList"]) == 68


@pytest.mark.parametrize("missing_roster", [False, True])
def test_incomplete_extraction_preserves_previous_output(missing_roster, tmp_path, monkeypatch):
    rows = [archived_announcement(22014, "7.2版本更新说明")]
    error = "No banner announcements were extracted"
    if missing_roster:
        bad_announcement = archived_announcement(21983, "「炎天铸名」祈愿")
        bad_announcement["content"] = bad_announcement["content"].replace("4星武器：", "四星装备：")
        rows.append(bad_announcement)
        error = "ann_id=21983.*Missing Chronicled Wish roster sections: 4星武器"
    monkeypatch.setattr(main, "fetch_announcement_snapshot", lambda client: snapshot_for(rows))
    monkeypatch.chdir(tmp_path)
    output = Path("banner-data.json")
    output.write_text('{"previous": "banner"}', encoding="utf-8")
    client = ItemLookup()

    with pytest.raises(ValueError, match=error):
        main.refresh_all_banner_data(client)

    assert output.read_text(encoding="utf-8") == '{"previous": "banner"}'
    assert not client.ids
