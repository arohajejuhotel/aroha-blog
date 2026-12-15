"""장소가 아닌 주제(버스·공항 이동 등)에 쓰는 사진 묶음 (2026-12-15).

관광공사 검색은 장소 이름으로만 사진을 찾는다. 그래서 '제주 버스 정보 시스템' 글에
성산일출봉 사진만 들어간 일이 있었다. 이런 주제는 assets/topic/<묶음>/ 에 미리 골라 둔
사진을 쓴다. 사진·출처·해당 주제 판별식은 config/topic_photos.json 에 있다.
사진을 늘리려면 파일을 넣고 JSON 에 한 줄 더한다 (출처 표기가 가능한 사진만).
"""
import json
import random
import re

from src import settings

CONFIG = settings.ROOT / "config" / "topic_photos.json"
FIELDS = ("ko", "en", "kw_ko", "kw_en", "search_keyword")


def match(topic: dict) -> dict:
    """주제에 맞는 사진 묶음. 없으면 빈 dict. q(FAQ)는 곁가지 질문이 많아 보지 않는다."""
    text = " ".join(str(topic.get(k, "")) for k in FIELDS)
    for name, group in json.loads(CONFIG.read_text(encoding="utf-8")).items():
        if re.search(group["match"], text, re.I) and not (
                group.get("skip") and re.search(group["skip"], text, re.I)):
            return {"name": name, **group}
    return {}


def find(group: dict, topic: dict, lang: str, image_base: str, count: int, used: set) -> list:
    """주제 낱말에 맞는 사진 → 덜 쓴 사진 순으로 count 장. tour_photos.find 와 같은 형태로 돌려준다."""
    text = " ".join(str(topic.get(k, "")) for k in FIELDS).lower()
    root = image_base.rsplit("/", 1)[0]  # .../assets/img → .../assets
    out = []
    for p in group["photos"]:
        url = f"{root}/topic/{group['name']}/{p['file']}"
        hits = sum(1 for w in p.get("words", []) if w.lower() in text)
        credit = f"{'사진' if lang == 'ko' else 'Photo'}: {p['source']}"
        out.append(((-hits, url in used, random.random()), {
            "url": url, "title": p[lang], "place": p[lang], "credit": credit,
            "source": p["source"], "editable": p.get("editable", False),
            "local": str(settings.ROOT / "assets" / "topic" / group["name"] / p["file"])}))
    return [p for _, p in sorted(out, key=lambda x: x[0])[:count]]
