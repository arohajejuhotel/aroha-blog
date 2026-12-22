# -*- coding: utf-8 -*-
"""한국어 블로그 글을 인스타그램 캐러셀로 다시 짠다 (2026-10-17).

흐름
  1. write()        Claude 가 글을 카드 문구 + 캡션 + 대체 텍스트로 바꾼다 (프런트 직원 말투)
  2. pick_photos()  카드마다 내용에 맞는 사진을 Claude 가 보고 고른다
  3. package()      insta_cards 로 1080x1350 카드를 그리고 캡션 파일과 함께 모은다
  4. 저장/발행      INSTAGRAM_MODE
                    - preview (기본): 구글 드라이브 '인스타그램 게시물/아로하/날짜 제목' 에 저장 → 사람이 올린다
                    - publish: Instagram API 로 캐러셀 발행 (INSTAGRAM_ACCESS_TOKEN 필요)
                    - off: 아무것도 안 한다

사진은 글자를 얹고 자르기 때문에 '변형 가능한' 사진만 쓴다:
호텔이 직접 찍은 사진 + 한국관광공사 공공누리 제1유형 (출처 표기).
"""
import io
import json
import os
import re
import time
from pathlib import Path

import requests
from PIL import Image

from src import cliche, insta_cards

PROMPT = """아래 블로그 글을 인스타그램 캐러셀(카드 여러 장) 게시물로 다시 짠다.

[글 제목] {title}
[블로그 주소] {url}
[호텔 팩트 — 숫자·시간·요금은 여기와 본문에 있는 것만 쓴다]
{facts}
[글 본문]
{body}

말투 (가장 중요)
- 호텔아로하 프런트 직원이 손님에게 말해 주듯 쓴다. 존댓말 구어체(~요, ~거든요, ~세요).
  "~습니다/~입니다" 체는 쓰지 않는다.
- 설명문·보고서 말투 금지. "~할 수 있습니다", "~를 소개합니다", "완벽 정리", "꿀팁", "알아보세요" 같은
  AI·광고 티 나는 표현을 쓰지 않는다.
- 손님이 실제로 묻는 질문을 그대로 소제목으로 써도 좋다. 예: "배표 미리 끊어야 해요?"
- 겪지 않은 일화("어제 오신 손님이…")를 지어내지 않는다. 의견("제 추천은 첫 배")은 괜찮다.
- 호텔 단점(객실 크기, 없는 시설, 일회용품, 조식)은 쓰지 않는다.
- 호텔에 관한 사실(거리, 시설, 운영 시간)은 **팩트의 표현을 그대로** 쓴다. 본문과 다르면 팩트가 맞다.
  예) 성산일출봉 도보 5분(5~10분 아님), GS25 06:00~24:00(24시간 아님). 팩트에 없는 시설·숫자는 쓰지 않는다.

구성
- cover_lines: 표지 제목 2줄. 줄당 12자 안팎. 궁금해서 넘기게 만드는 말.
- cards: 정보 카드 4장 + 마지막에 요약 카드 1장 (총 5장). 카드 하나에 정보 하나. 글에서 가장 쓸모 있는 것만.
  heading 은 16자 이내, body 는 2~3줄(줄바꿈 \\n, 줄당 22자 안팎).
  layout 으로 장마다 모양을 바꿔 넘길 때 리듬이 생기게 한다. 같은 layout 을 두 장 연달아 쓰지 않는다.
    - "full": 사진이 화면 전체, 아래에 글. 풍경·분위기가 사는 장. photo_hint 필수.
    - "split": 위 사진 + 아래 글. 설명이 조금 더 필요한 장. photo_hint 필수.
    - "big": 사진 없이 핵심 숫자·한마디를 크게. "big" 에 8자 이내 (예: "11,500원", "18:30", "도보 5분").
      숫자가 핵심인 장이 있을 때만, 많아야 1장.
    - "summary": 맨 마지막 정보 카드에만. 저장해 둘 핵심을 "rows" 에 [항목, 값] 4~6개 (값은 22자 이내).
      heading 은 주제가 드러나게 (예: "우도 페리 한 장 요약"). 카드 위에 이미 "저장해 두고 보세요" 태그가
      붙으므로 heading 에 '저장' 이라는 말을 쓰지 않는다.
  추천 순서 예: full → big → split → full → summary (숫자가 없으면 full → split → full → split → summary)
  photo_hint: 이 카드에 어울리는 사진 장면 (예: "우도봉 등대", "성산항 여객선", "객실 창밖 바다").
- cta_heading: 마지막 카드 제목. 글 주제와 호텔을 잇는 한 줄 (16자 이내). 예: "우도 터미널까지 걸어서 10분"
- cta_points: 호텔 강점 3개 (각 16자 이내, 팩트에 있는 것만).
- caption: 3~5줄. 첫 줄은 훅(질문이나 공감), 가운데 핵심 1~2줄, 마지막 줄 "예약·문의는 프로필 링크에서".
  블로그 주소는 넣지 않는다 (인스타 캡션 링크는 눌리지 않는다).
- hashtags: 8~12개. 지역+주제 위주 (#성산숙소 #우도여행 처럼 붙여쓴 실제 검색어). #호텔아로하 포함.

다음 JSON 하나만 출력한다:
{{"cover_lines": ["", ""],
 "cards": [{{"layout": "full", "heading": "", "body": "", "photo_hint": ""}},
           {{"layout": "big", "big": "", "heading": "", "body": ""}},
           {{"layout": "summary", "heading": "", "rows": [["", ""]]}}],
 "cta_heading": "", "cta_points": ["", "", ""], "caption": "", "hashtags": ["#"]}}"""

PHOTO_PROMPT = """인스타그램 카드에 넣을 사진을 고른다. 위 사진 {n}장(0번부터)이 후보다.

[게시물 주제] {title}
[장마다 필요한 장면]
{wants}

규칙
- 0번 장(표지)은 위쪽 절반에 큰 흰 글자를 얹는다. 하늘·바다처럼 위쪽이 단순한 사진, 사진 안 글자가 적은 사진.
- 각 장 내용과 실제로 맞는 사진을 고른다. 맞는 게 없으면 그 주제 장소의 분위기가 사는 사진.
- 같은 사진을 두 번 쓰지 않는다 (후보가 모자라면 예외).
- 주제와 맞는 장소 사진을 최우선으로 쓴다. 객실·욕실 같은 실내 사진은 주제가 호텔·객실일 때만.
  주제 장소 사진이 모자라면 실내 사진보다 성산·제주 바다·풍경 사진으로 채운다.
- 사진 안에 큰 글자·제목·그래픽이 들어간 사진(다른 게시물 썸네일, 포스터 등)은 어느 장에도 쓰지 않는다.
- alts: 고른 사진마다 대체 텍스트 한 문장. 사진에 실제로 보이는 것만 쓴다 (장소를 확신할 수 없으면
  "제주 바닷가 풍경"처럼 일반적으로).
다음 JSON 하나만 출력한다: {{"pick": [장0 사진번호, 장1 사진번호, ...], "alts": ["장0 설명", ...], "reason": "한 줄"}}"""


# 사진 안에 큰 글자가 들어간 호텔 사진 (예전 블로그 썸네일). 카드에 쓰지 않는다.
TEXT_PHOTOS = {"surroundings-seongsan-73f59874.jpg"}


# 주제 장소 사진이 모자랄 때 채우는 호텔 근처 대표 장소
NEARBY = ["성산일출봉", "광치기해변", "섭지코지", "우도"]


def gather_candidates(env, topic: dict, places: list, manifest: list, usage, recent: set,
                      used_blog: set = frozenset()) -> list:
    """카드 사진 후보: 주제 장소(관광공사 제1유형) → 근처 대표 장소 → 호텔 풍경·외관 → 주제 태그 호텔 사진."""
    from src import images, settings, tour_photos, topic_photos
    cands = []

    def add_place(ps, limit):
        got = 0
        for c in tour_photos.find(env.tour_key, ps, "ko", 10, used_blog):
            if c.get("editable") and got < limit:
                cands.append({"url": c["url"], "credit": c["credit"]})
                got += 1
        for c in tour_photos.thumbnail_candidates(env.tour_key, ps, used_blog):
            if got < limit:
                cands.append({"url": c["url"], "credit": tour_photos._credit("ko", c["license"])})
                got += 1

    group = topic_photos.match(topic)
    if group:  # 버스·공항 주제: 글자를 얹어도 되는 묶음 사진 + 호텔 외관
        cands += [c for c in topic_photos.find(group, topic, "ko", env.image_base, 20, used_blog)
                  if c["editable"]]
        hotel = images.pick(manifest, ["exterior"], 6, usage)
    else:
        add_place(places, 8)
        add_place([p for p in NEARBY if p not in places][:2], 3)
        hotel = images.pick(manifest, ["surroundings", "exterior"], 6, usage)
        hotel = images.unique(hotel + images.pick(manifest, topic.get("img", ["surroundings"]), 4, usage))
    for img in hotel:
        cands.append({"url": f"{env.image_base}/{img['file']}", "credit": "",
                      "local": str(settings.ROOT / "assets" / "img" / img["file"])})
    return tidy_candidates(cands, recent, limit=14)


def tidy_candidates(cands: list, recent: set = frozenset(), limit: int = 12) -> list:
    """중복·글자 사진을 빼고 후보를 정리한다.

    주제 장소 사진(관광공사, credit 있음)이 호텔 사진보다 먼저다. 주제와 맞는 사진이 가장 중요하므로
    최근 게시물(recent)에 쓴 사진도 빼지 않고 같은 묶음 안에서 뒤로만 미룬다."""
    seen, groups = set(), {(0, False): [], (0, True): [], (1, False): [], (1, True): []}
    for c in cands:
        if c["url"] in seen or c["url"].rsplit("/", 1)[-1] in TEXT_PHOTOS:
            continue
        seen.add(c["url"])
        groups[(0 if c.get("credit") else 1, c["url"] in recent)].append(c)
    place = groups[(0, False)] + groups[(0, True)]
    hotel = groups[(1, False)] + groups[(1, True)]
    # 장소 사진은 최대 9장, 나머지는 호텔 사진
    out = place[:9] + hotel
    return out[:limit]


def _plain(body_html: str) -> str:
    t = re.sub(r"<script.*?</script>", "", body_html, flags=re.S)
    t = re.sub(r"<(br|/p|/h[1-6]|/li)[^>]*>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _json(text: str) -> dict:
    return json.loads(text[text.index("{"): text.rindex("}") + 1], strict=False)


def write(client, model: str, title: str, url: str, body_html: str, hotel: dict,
          today: str = "") -> dict:
    facts = {k: hotel[k] for k in ("name_ko", "concept_ko", "checkin", "checkout", "rooms",
                                   "amenities_ko", "walking_distance_ko", "verified_facts",
                                   "honest_limits", "not_offered") if k in hotel}
    facts["selling_points"] = [p["ko"] for p in hotel.get("selling_points", [])]
    prompt = PROMPT.format(title=title, url=url or "(주소 미정)",
                           facts=json.dumps(facts, ensure_ascii=False)[:4000],
                           body=_plain(body_html)[:8000])
    if today:
        prompt += (f"\n\n[게시일] {today}. 글이 다른 달에 쓰였으면 지금 계절에 맞게 쓴다. "
                   "지난 달에만 해당하는 내용(예: '9월엔', 지난 행사 일정)은 빼거나 바꾸고, "
                   "이번 달 시간·일정이 글과 팩트에 없으면 숫자로 단정하지 않는다.")
    prompt += "\n\n" + cliche.RULE
    resp = client.messages.create(model=model, max_tokens=8000,
                                  messages=[{"role": "user", "content": prompt}])
    post = _json("".join(b.text for b in resp.content if getattr(b, "type", "") == "text"))
    # 내용이 빈 카드, 마지막 예약 카드와 겹치는 카드는 뺀다
    cta = post.get("cta_heading", "").replace(" ", "")
    cards = []
    for c in post["cards"]:
        layout = c.get("layout", "split")
        if layout not in ("full", "split", "big", "summary"):
            c["layout"] = layout = "split"
        filled = c.get("rows") if layout == "summary" else c.get("body", "").strip()
        if layout == "big" and not c.get("big", "").strip():
            c["layout"] = "split"
        if filled and c.get("heading", "").replace(" ", "") != cta:
            cards.append(c)
    post["cards"] = cards[:6]
    return cliche.scrub_fields(client, model, post,
                               ("cover_lines", "cards", "cta_heading", "cta_points", "caption"), "존댓말 구어체")


def photo_cards(post: dict) -> list:
    """사진이 들어가는 카드 (표지 다음 순서)."""
    from src.insta_cards import PHOTO_LAYOUTS
    return [c for c in post["cards"] if c.get("layout", "split") in PHOTO_LAYOUTS]


def pick_photos(client, model: str, post: dict, title: str, cands: list,
                recent: set = frozenset()) -> list:
    """사진이 들어가는 장(표지 + full·split 카드)마다 후보 번호를 고른다. 실패하면 앞에서부터 차례로.
    고른 사진을 보고 쓴 대체 텍스트로 post["alts"] 를 채운다 (사진 없는 카드는 카드 내용으로)."""
    pcards = photo_cards(post)
    slots = 1 + len(pcards)
    fallback = [i % len(cands) for i in range(slots)]
    _fill_alts(post, None)
    if len(cands) < 2:
        return fallback
    cands = cands[:14]
    wants = "\n".join([f"0번 장(표지): {' '.join(post['cover_lines'])}"] +
                      [f"{i}번 장: {c['heading']} — {c.get('photo_hint', '')}"
                       for i, c in enumerate(pcards, 1)])
    # 관광공사 사진 일부가 http 주소로 온다. Claude 는 https 만 받는다.
    content = [{"type": "image", "source": {"type": "url",
                                            "url": re.sub(r"^http://", "https://", c["url"])}}
               for c in cands]
    text_prompt = PHOTO_PROMPT.format(n=len(cands), title=title, wants=wants)
    seen_before = [i for i, c in enumerate(cands) if c["url"] in recent]
    if seen_before:
        text_prompt += (f"\n- {seen_before}번 사진은 바로 앞 게시물들에 이미 썼다. 피드에 나란히 보이므로 "
                        "표지(0번 장)에는 절대 쓰지 않고, 다른 장도 대신할 사진이 있으면 쓰지 않는다.")
    content.append({"type": "text", "text": text_prompt})
    text = ""
    try:
        # 사진 12장을 보고 생각하는 데 토큰이 꽤 든다. 모자라면 답(JSON) 없이 끝난다.
        resp = client.messages.create(model=model, max_tokens=8000,
                                      messages=[{"role": "user", "content": content}])
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        if not text:
            raise ValueError(f"빈 응답 (stop_reason={resp.stop_reason})")
        pick = _json(text)
        idx = [int(i) for i in pick["pick"]][:slots]
        if len(idx) < slots or not all(0 <= i < len(cands) for i in idx):
            return fallback
        alts = [str(a) for a in pick.get("alts", [])][:slots]
        if len(alts) == slots:
            _fill_alts(post, alts)
        print(f"  [insta] 사진 선택 {idx} — {pick.get('reason', '')}")
        return idx
    except Exception as exc:  # noqa: BLE001
        print(f"  [insta] 사진 선택 실패, 순서대로 사용 ({type(exc).__name__}: {str(exc)[:200]}"
              f"{' / 응답: ' + text[:200] if text else ''})")
        return fallback


def _fill_alts(post: dict, photo_alts) -> None:
    """장 순서대로 대체 텍스트를 만든다. photo_alts 는 사진 장(표지 + full·split) 설명, 없으면 카드 문구로."""
    pa = list(photo_alts or [])
    alts = [pa.pop(0) if pa else " ".join(post["cover_lines"])]
    for c in post["cards"]:
        layout = c.get("layout", "split")
        if layout == "big":
            alts.append(f"{c.get('big', '')} — {c['heading']} 안내 카드")
        elif layout == "summary":
            alts.append(f"{c['heading']} 카드")
        else:
            alts.append(pa.pop(0) if pa else c["heading"])
    post["alts"] = alts + ["호텔아로하 예약 안내 카드"]


def _load(c: dict) -> Image.Image:
    if c.get("local") and Path(c["local"]).exists():
        return Image.open(c["local"])
    resp = requests.get(c["url"], timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    resp.raise_for_status()
    return Image.open(io.BytesIO(resp.content))


def package(post: dict, cands: list, idx: list, cat: str, out_dir: Path, stem: str) -> list:
    """카드 이미지 + 캡션 파일을 out_dir 에 만든다. 파일 목록(카드 먼저)을 돌려준다."""
    chosen = [cands[i] for i in idx]
    slides = {k: post[k] for k in ("cover_lines", "cards", "cta_heading", "cta_points")}
    cards = insta_cards.build(slides, [_load(c) for c in chosen], out_dir, stem, cat,
                              credits=[c.get("credit", "") for c in chosen])
    caption = post["caption"].strip() + "\n\n" + " ".join(post.get("hashtags", []))
    alts = post.get("alts", [])
    credit_note = sorted({c["credit"] for c in chosen if c.get("credit")})
    guide = [caption, "", "─" * 20, "대체 텍스트 (장마다 접근성 → 대체 텍스트에 붙여넣기)"]
    guide += [f"{i}. {a}" for i, a in enumerate(alts, 1)]
    if credit_note:
        guide += ["", " / ".join(credit_note)]
    txt = out_dir / f"{stem}-캡션.txt"
    txt.write_text("\n".join(guide) + "\n", encoding="utf-8")
    return cards + [txt]


# --- Instagram API 발행 ---------------------------------------------------------
# Instagram API with Instagram Login. 토큰을 받은 뒤 처음 켤 때 반드시 한 번 검수한다.
GRAPH = "https://graph.instagram.com/v21.0"


def can_publish() -> bool:
    return bool(os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
                and os.environ.get("INSTAGRAM_USER_ID", "").strip())


def _post(path: str, **data) -> dict:
    data["access_token"] = os.environ["INSTAGRAM_ACCESS_TOKEN"].strip()
    resp = requests.post(f"{GRAPH}/{path}", data=data, timeout=60)
    body = resp.json()
    if resp.status_code != 200 or "error" in body:
        # 응답에 토큰이 들어가지 않으므로 메시지만 남긴다
        raise RuntimeError(f"Instagram API {path}: {body.get('error', {}).get('message', body)}")
    return body


def _wait_ready(container_id: str) -> None:
    token = os.environ["INSTAGRAM_ACCESS_TOKEN"].strip()
    for _ in range(30):
        r = requests.get(f"{GRAPH}/{container_id}",
                         params={"fields": "status_code", "access_token": token}, timeout=30).json()
        if r.get("status_code") == "FINISHED":
            return
        if r.get("status_code") == "ERROR":
            raise RuntimeError(f"Instagram 컨테이너 처리 실패: {container_id}")
        time.sleep(4)
    raise RuntimeError("Instagram 컨테이너 처리 시간 초과")


def host(cards: list) -> list:
    """카드를 저장소에 한 번에 커밋·푸시하고 jsDelivr 주소 목록을 돌려준다 (썸네일과 같은 방식).
    cards 는 저장소 안(assets/insta/...)에 있어야 한다."""
    from src import thumbnail
    rels = [Path(c).relative_to(thumbnail.ROOT).as_posix() for c in cards]
    thumbnail._git("add", *rels)
    thumbnail._git("commit", "-m", f"chore: instagram cards {Path(cards[0]).stem}")
    for _ in range(3):
        try:
            thumbnail._git("push", "origin", "HEAD")
            break
        except Exception:  # noqa: BLE001
            thumbnail._git("pull", "--rebase", "origin", "main")
    else:
        raise RuntimeError("인스타 카드 푸시 실패")
    sha = thumbnail._git("rev-parse", "HEAD")
    urls = [f"https://cdn.jsdelivr.net/gh/{thumbnail._repo_slug()}@{sha}/{r}" for r in rels]
    for _ in range(12):  # jsDelivr 가 가져올 때까지
        if all(requests.head(u, timeout=15).status_code == 200 for u in urls):
            break
        time.sleep(5)
    return urls


def publish(image_urls: list, caption: str, alts: list) -> str:
    """공개 주소의 JPEG 들로 캐러셀을 발행하고 게시물 id 를 돌려준다."""
    uid = os.environ["INSTAGRAM_USER_ID"].strip()
    children = []
    for i, url in enumerate(image_urls):
        extra = {"alt_text": alts[i]} if i < len(alts) and alts[i] else {}
        c = _post(f"{uid}/media", image_url=url, is_carousel_item="true", **extra)
        children.append(c["id"])
    for c in children:
        _wait_ready(c)
    carousel = _post(f"{uid}/media", media_type="CAROUSEL", children=",".join(children),
                     caption=caption)
    _wait_ready(carousel["id"])
    return _post(f"{uid}/media_publish", creation_id=carousel["id"])["id"]
