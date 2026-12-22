"""포스팅에 쓸 사진을 태그 기준으로 고른다.

같은 사진이 매번 반복되지 않도록, 이미 사용한 횟수가 적은 사진을 먼저 쓴다.
"""

import random
from collections import Counter
from functools import lru_cache

from PIL import Image

from src import settings

SAME_PHOTO_BITS = 10  # 256비트 중 이만큼 이하로 다르면 같은 사진으로 본다


@lru_cache(maxsize=None)
def _fingerprint(file: str):
    """사진 생김새 지문. 파일 이름·형식이 달라도 같은 장면이면 거의 같다."""
    try:
        with Image.open(settings.ROOT / "assets" / "img" / file) as im:
            px = im.convert("L").resize((17, 16), Image.LANCZOS).tobytes()
    except OSError:
        return None
    return sum(1 << (r * 16 + c) for r in range(16) for c in range(16)
               if px[r * 17 + c] > px[r * 17 + c + 1])


def same_photo(a: str, b: str) -> bool:
    if a == b:
        return True
    x, y = _fingerprint(a), _fingerprint(b)
    return x is not None and y is not None and bin(x ^ y).count("1") <= SAME_PHOTO_BITS


def unique(items: list) -> list:
    """같은 사진(복사본 포함)은 처음 것만 남긴다."""
    kept = []
    for item in items:
        if not any(same_photo(item["file"], k["file"]) for k in kept):
            kept.append(item)
    return kept


def _score(image, usage: Counter, wanted: list) -> tuple:
    """정렬 키: (사용횟수, -태그일치수, 랜덤)"""
    hits = sum(1 for t in wanted if t in image["tags"])
    return (usage.get(image["file"], 0), -hits, random.random())


def pick(manifest: list, wanted_tags: list, count: int, usage: Counter) -> list:
    """wanted_tags 에 맞는 사진을 count 장 고른다. 모자라면 태그 범위를 넓힌다."""
    # 운영하지 않는 시설(조식 등) 사진은 쓰지 않는다
    manifest = [i for i in manifest if not i.get("exclude")]
    chosen = []
    seen = set()

    def fresh(image) -> bool:
        return not any(same_photo(image["file"], c["file"]) for c in chosen)

    # 1순위: 요청된 태그를 순서대로 훑으며 태그당 최소 1장씩 확보
    for tag in wanted_tags:
        pool = [i for i in manifest if tag in i["tags"] and i["file"] not in seen and fresh(i)]
        if not pool:
            continue
        pool.sort(key=lambda i: _score(i, usage, wanted_tags))
        chosen.append(pool[0])
        seen.add(pool[0]["file"])
        if len(chosen) >= count:
            return chosen

    # 2순위: 요청 태그 중 아무거나 걸리는 사진
    pool = [
        i for i in manifest
        if i["file"] not in seen and any(t in i["tags"] for t in wanted_tags)
    ]
    pool.sort(key=lambda i: _score(i, usage, wanted_tags))
    for img in pool:
        if len(chosen) >= count:
            return chosen
        if not fresh(img):
            continue
        chosen.append(img)
        seen.add(img["file"])

    # 3순위: 호텔 대표 이미지로 채운다
    fallback = [
        i for i in manifest
        if i["file"] not in seen
        and any(t in i["tags"] for t in ("exterior", "surroundings", "lobby", "room"))
    ]
    fallback.sort(key=lambda i: _score(i, usage, ["exterior"]))
    for img in fallback:
        if len(chosen) >= count:
            break
        if not fresh(img):
            continue
        chosen.append(img)
        seen.add(img["file"])

    return chosen


def usage_counter(state: dict) -> Counter:
    """지금까지 각 사진을 몇 번 썼는지 센다.

    주제 풀을 언어별로 나누기 전에는 'images' 하나였고, 지금은
    'ko_images' / 'en_images' 로 나뉜다. 둘 다 센다.
    """
    counter = Counter()
    for post in state.get("posts", []):
        for key in ("images", "ko_images", "en_images"):
            for f in post.get(key, []):
                counter[f] += 1
    return counter


def to_refs(images: list, base_url: str, lang: str) -> list:
    """생성 모델에게 넘길 이미지 참조 목록."""
    return [
        {
            "id": f"IMG{n + 1}",
            "url": f"{base_url}/{img['file']}",
            "alt": img["alt_ko"] if lang == "ko" else img["alt_en"],
            "orientation": img["orientation"],
            "tags": img["tags"],
        }
        for n, img in enumerate(images)
    ]
