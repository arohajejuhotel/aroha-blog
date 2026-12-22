"""매일 아침 실행되는 메인 스크립트.

한국어와 영어는 검색 의도가 달라 주제 풀을 따로 쓴다.
 - 한국어: config/topics.json     (성산 맛집, 물때, 주차 등)
 - 영어:   config/topics_en.json  (렌터카 필요 여부, 버스, 결제, 일정 등)

    python -m src.publish              # 한글 + 영어 각 1편
    python -m src.publish --dry-run    # 발행하지 않고 HTML 만 out/ 에 저장
    python -m src.publish --draft      # 초안으로만 올림 (검수용)
    python -m src.publish --lang en    # 한 언어만
    python -m src.publish --topic x02  # 특정 주제 강제 (양쪽 풀에서 id 로 찾음)
"""

import argparse
import datetime as dt
import re
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import demand, figures, gdrive, images, naver, related, render, settings, thumbnail, tour_photos, topic_photos, vision, writer  # noqa: E402
from src.blogger import Blogger  # noqa: E402

KST = ZoneInfo("Asia/Seoul")
OUT = settings.ROOT / "out"


def done_ids(state: dict, lang: str) -> set:
    """이미 다룬 주제 id. 언어별로 따로 센다."""
    key = f"{lang}_topic"
    done = set()
    for post in state.get("posts", []):
        if post.get(key):
            done.add(post[key])
        # 주제 풀을 분리하기 전에 쌓인 기록 (한 주제를 두 언어로 썼다)
        elif post.get("topic_id"):
            done.add(post["topic_id"])
    return done


def in_window(topic: dict, day: str) -> bool:
    """기간 한정 주제(전국체전 등)의 발행 가능 기간인지. window 가 없으면 항상 참."""
    window = topic.get("window")
    return not window or window[0] <= day <= window[1]


def choose_topic(pool: list, done: set, forced: str, month: int, day: str = "") -> dict:
    if forced:
        for t in pool:
            if t["id"] == forced:
                return t
        return {}

    day = day or dt.datetime.now(KST).strftime("%Y-%m-%d")
    # 기간이 지난 이벤트 주제는 다시 쓰지 않는다
    remaining = [t for t in pool if t["id"] not in done and in_window(t, day)]
    if not remaining:
        return {}

    # 기간 한정 주제가 기간 안이면 가장 먼저 쓴다
    timely = [t for t in remaining if t.get("window")]
    if timely:
        return timely[0]

    # 이번 달에 맞는 계절 주제를 우선한다
    seasonal = [t for t in remaining if month in t.get("months", [])]
    if seasonal:
        return seasonal[0]
    # 제철이 아닌 계절 주제는 뒤로 미룬다
    evergreen = [t for t in remaining if not t.get("months")]
    return (evergreen or remaining)[0]


def permalink_title(topic: dict, lang: str) -> str:
    """주소로 쓸 영문 제목.

    Blogger 는 발행되는 순간의 제목으로 주소를 정한다. 한글 제목만으로는
    영문 슬러그가 만들어지지 않아 주소에 숫자만 남는다.
    """
    base = re.sub(r"[^a-zA-Z0-9\s-]", " ", topic["kw_en"]).strip()
    base = re.sub(r"\s+", " ", base)
    return f"{base} guide" if lang == "en" else f"{base} {topic['id']}"


def season_note(month: int, lang: str) -> str:
    if lang == "ko":
        return f"\n- 오늘은 {month}월이다. 지금 계절에 실제로 해당하는 이야기로 쓴다."
    return (f"\n- It is currently month {month} in Jeju. Write for this season."
            "\n- The reader is planning a trip from outside Korea. Explain what a "
            "Korean traveller would take for granted: how to pay, whether English "
            "works, how check-in works and what the hotel offers.")


def facts_note(topic: dict, lang: str) -> str:
    """시기성 주제는 확인된 사실만 쓰도록 근거 목록을 함께 넘긴다."""
    facts = topic.get("facts")
    if not facts:
        return ""
    head = ("\n[확인된 사실 — 이 목록에 없는 일정·장소·숫자는 지어내지 않는다]"
            if lang == "ko" else
            "\n[Verified facts - do not invent dates, venues or numbers beyond this list]")
    return head + "".join(f"\n- {f}" for f in facts)


def scope_note(seo: dict, lang: str) -> str:
    scope = seo.get("editorial_rules", {}).get("scope")
    if not scope:
        return ""
    if lang == "ko":
        return f"\n- {scope}"
    return ("\n- Topics cover all of Jeju, not only Seongsan. When the topic is in the west or "
            "south, mention Hotel Aroha only once or twice as an east-side base, never forced.")


# 같은 블로그에 하루 이 편수를 넘겨 발행하지 않는다 (정기 2편 + 특집 1편)
MAX_POSTS_PER_DAY = 3

# Blogger 에 올리는 언어. 2026-11-19 사용자 결정: 구글에서 노출된 글이 영어뿐이고
# 한국 사람은 네이버로 찾으므로 당분간 Blogger 는 영어만. 한국어 글은 계속 써서
# 네이버 원고·인스타 게시물로만 쓴다. 되돌리려면 Secret/환경변수 BLOGGER_LANGS=ko,en.
BLOGGER_LANGS = {s.strip() for s in settings.env("BLOGGER_LANGS", "en").split(",") if s.strip()}

# 영어 글 발행 요일(한국시간, 0=월). 2026-11-20 사용자 결정: 당분간 영어 글은 주 3편(월·수·금).
# 한국어(네이버 원고·인스타)는 매일 그대로. 수동 실행(--lang en, --topic, --force)은 요일과 상관없이 발행.
EN_DAYS = {int(d) for d in settings.env("EN_DAYS", "0,2,4").split(",") if d.strip()}


def posts_on(state: dict, day: str) -> int:
    """그날 이미 공개 발행한 글 수 (언어 합산)."""
    return sum(1 for p in state.get("posts", []) if p.get("date") == day
               for lang in ("ko", "en") if p.get(lang, {}).get("url"))


POINTS_PER_POST = 3  # always 문장 외에 글마다 돌아가며 넣을 장점 수


def pick_points(hotel: dict, state: dict, lang: str) -> list:
    """글마다 다른 장점을 쓰도록, 지금까지 덜 쓴 장점부터 고른다."""
    import random
    used = {}
    for post in state.get("posts", []):
        for pid in post.get(f"{lang}_points", []):
            used[pid] = used.get(pid, 0) + 1
    pool = hotel.get("selling_points", [])
    always = [p for p in pool if p.get("always")]
    rest = sorted((p for p in pool if not p.get("always")),
                  key=lambda p: (used.get(p["id"], 0), random.random()))
    return always + rest[:POINTS_PER_POST]


def hotel_for_post(hotel: dict, points: list, lang: str) -> dict:
    """생성 모델에 넘길 팩트시트. 이번 글의 장점만 남겨 같은 자랑이 반복되지 않게 한다."""
    h = {k: v for k, v in hotel.items() if k not in ("selling_points", "strengths")}
    h["selling_points"] = [{"id": p["id"], "always": bool(p.get("always")), "text": p[lang]}
                           for p in points]
    return h


# 장소 키워드가 없는 예전 주제는 사진 태그로 장소를 짐작한다
TAG_PLACES = {"sunrise-peak": "성산일출봉", "udo": "우도", "seopjikoji": "섭지코지",
              "gwangchigi": "광치기해변"}
KTO_PER_POST = 3
TOPIC_PER_POST = 4  # 버스·공항 같은 주제 묶음 사진 (config/topic_photos.json)


def topic_places(topic: dict) -> list:
    if topic.get("place"):
        return topic["place"]
    places = [TAG_PLACES[t] for t in topic.get("img", []) if t in TAG_PLACES]
    return places or ["성산일출봉"]


def used_photo_urls(state: dict) -> set:
    used = set()
    for post in state.get("posts", []):
        for key in ("ko_photos", "en_photos"):
            used.update(post.get(key, []))
    return used


def make_thumbnail(env, topic, post, lang, picked_hotel, used, day, dry_run):
    """모바일 세로 썸네일을 만들어 주소를 돌려준다. 실패해도 발행은 계속한다."""
    try:
        places = topic_places(topic)
        group = topic_photos.match(topic)
        # 후보: 변형 가능한 관광공사 사진(Type1) + 호텔이 직접 찍은 사진. Claude 가 보고 고른다.
        if group:  # 교통 주제는 관광지 풍경 대신 주제 묶음 사진만 후보로 쓴다
            cands = [c for c in topic_photos.find(group, topic, lang, env.image_base, 20, used)
                     if c["editable"]]
            cands = [c for c in cands if c["url"] not in used] or cands  # 본문과 겹치지 않게
            picked_hotel = [] if cands else picked_hotel
        else:
            cands = [{"url": c["url"], "credit": tour_photos._credit(lang, c["license"])}
                     for c in tour_photos.thumbnail_candidates(env.tour_key, places, used)]
        cands += [{"url": f"{env.image_base}/{p['file']}", "credit": "",
                   "local": str(settings.ROOT / "assets" / "img" / p["file"])}
                  for p in picked_hotel if p.get("orientation") != "portrait"]
        if not cands:
            cands = [{"url": f"{env.image_base}/{picked_hotel[0]['file']}", "credit": "",
                      "local": str(settings.ROOT / "assets" / "img" / picked_hotel[0]["file"])}]
        choice = cands[0]
        if len(cands) >= 2:
            import anthropic
            pick = vision.choose(anthropic.Anthropic(api_key=env.anthropic_key), env.model,
                                 post["title"], topic.get("ko") or topic.get("en", ""),
                                 [c["url"] for c in cands], 0)
            if pick:
                choice = cands[pick["thumb"]]
        photo = thumbnail.load_photo(choice.get("local") or choice["url"])
        credit = choice["credit"]
        lines = post.get("thumb_lines") or thumbnail.fallback_lines(post["title"])
        out = thumbnail.THUMB_DIR / f"{day}-{topic['id']}-{lang}.jpg"
        thumbnail.make(lines, topic["cat"], lang, photo, credit, out,
                       badge=tuple(topic.get("badge", ())) if lang == "ko" else ())
        if dry_run:
            return {"url": out.resolve().as_uri(), "alt": post["title"], "credit": credit,
                    "source": choice["url"]}
        return {"url": thumbnail.publish(out), "alt": post["title"], "credit": credit,
                "source": choice["url"]}
    except Exception as exc:  # noqa: BLE001 — 썸네일 때문에 그날 발행을 놓치지 않는다
        print(f"[warn] ({lang}) 썸네일 생성 실패, 썸네일 없이 진행: {type(exc).__name__}: {exc}")
        return None


def save_naver_version(env, topic, post, url, picked, kto, points, day, thumb_source="") -> None:
    """한국어 글의 네이버 블로그용 원고와 사진을 구글 드라이브에 저장한다. 실패해도 발행에는 영향 없음."""
    if not gdrive.enabled():
        return
    try:
        import tempfile
        import urllib.request
        import anthropic
        tmp = Path(tempfile.mkdtemp())
        photos = []
        thumb = thumbnail.THUMB_DIR / f"{day}-{topic['id']}-ko.jpg"
        if thumb.exists():
            photos.append(thumb)
        # 썸네일 바탕으로 쓴 사진은 본문 사진에서 뺀다
        body_kto = [p for p in kto if p["url"] != thumb_source]
        body_picked = [p for p in picked if f"{env.image_base}/{p['file']}" != thumb_source]
        for i, p in enumerate(body_kto, 1):
            dst = tmp / f"kto{i}.jpg"
            try:
                if p.get("local"):
                    dst.write_bytes(Path(p["local"]).read_bytes())
                else:
                    dst.write_bytes(urllib.request.urlopen(
                        urllib.request.Request(p["url"], headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read())
            except OSError as exc:  # 사진 한 장 때문에 원고를 통째로 놓치지 않는다
                print(f"::warning title=TourAPI::사진 내려받기 실패 {type(exc).__name__}")
                continue
            photos.append(dst)
        photos += [settings.ROOT / "assets" / "img" / p["file"] for p in body_picked]
        lines = [
            "- 글쓴이는 호텔아로하 직원. 이 동네와 호텔을 자랑스러워하며 자신 있게 추천한다. 존댓말.",
            "- 호텔의 단점(객실 크기, 시설 연식, 없는 시설, 일회용품, 조식)은 절대 쓰지 않는다.",
            "- 목적은 **호텔아로하 홍보와 예약**이다. 존댓말(~습니다, ~요)로 쓴다.",
            "- 예약·인스타·전화 안내 블록은 원고 끝에 자동으로 붙으니 본문에 따로 쓰지 않는다.",
            "- 아래 호텔 장점 문장을 거의 그대로 넣는다:",
        ] + [f"  · {p['ko']}" for p in points]
        if kto:
            # 썸네일 출처는 썸네일 그림 안에 적혀 있으므로 본문 사진의 출처만 모은다
            sources = ", ".join(dict.fromkeys(p.get("source", "한국관광공사") for p in kto))
            lines.append(f"- 사진 출처를 밝혀야 하므로 글 맨 끝에 '사진 출처: {sources}' 한 줄을 그대로 넣는다.")
        extra = "\n".join(lines)
        client = anthropic.Anthropic(api_key=env.anthropic_key, max_retries=3, timeout=180.0)
        npost = naver.write(client, env.model, post["title"], topic.get("search_keyword") or topic.get("kw_ko", ""),
                            url, post["body_html"], len(photos), extra=extra)
        files = naver.package(npost, photos, tmp / "naver", footer_html=naver.footer(settings.hotel()))
        where = gdrive.save("아로하", day, npost["title"], files)
        print(f"[ok] (ko) 네이버용 원고 저장: 구글 드라이브/{where}")
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] (ko) 네이버용 원고 저장 실패 ({type(exc).__name__}: {exc})")


def save_instagram_version(env, topic, post, url, picked, kto, hotel, manifest, state, day) -> None:
    """한국어 글을 인스타 캐러셀로 만든다. INSTAGRAM_MODE: preview(기본, 드라이브 저장) / publish / off.
    실패해도 블로그 발행에는 영향 없음."""
    mode = settings.env("INSTAGRAM_MODE", "preview").lower()
    if mode == "off":
        return
    try:
        import tempfile
        import anthropic
        from src import instagram
        # 후보: 주제 장소 사진(관광공사 제1유형만 — 글자를 얹고 자르므로) + 근처 대표 장소 + 호텔 사진
        cands = instagram.gather_candidates(env, topic, topic_places(topic), manifest,
                                            images.usage_counter(state),
                                            set(state.get("insta_photos", [])), used_photo_urls(state))

        client = anthropic.Anthropic(api_key=env.anthropic_key, max_retries=3, timeout=180.0)
        ipost = instagram.write(client, env.model, post["title"], url, post["body_html"], hotel,
                                today=day)
        # 팔로우·저장·태그·언급 같은 행동 유도 한 줄을 날마다 바꿔 붙인다
        from src import insta_cta
        ipost["caption"] = insta_cta.add(ipost["caption"], day, "carousel")
        idx = instagram.pick_photos(client, env.model, ipost, post["title"], cands,
                                    set(state.get("insta_photos", [])))
        publishing = mode == "publish" and instagram.can_publish()
        out = (settings.ROOT / "assets" / "insta" / day) if publishing else Path(tempfile.mkdtemp())
        files = instagram.package(ipost, cands, idx, topic["cat"], out, f"{day}-{topic['id']}")
        # 다음 게시물이 같은 사진을 피하도록 최근 3개 게시물의 사진을 기록한다 (state 는 발행 후 커밋된다)
        state["insta_photos"] = (state.get("insta_photos", []) + [cands[i]["url"] for i in idx])[-15:]
        settings.save_state(state)
        cards = [f for f in files if f.suffix == ".jpg"]

        if publishing:
            caption = ipost["caption"].strip() + "\n\n" + " ".join(ipost.get("hashtags", []))
            media_id = instagram.publish(instagram.host(cards), caption, ipost.get("alts", []))
            print(f"[ok] (ko) 인스타 발행: {media_id}")
        if gdrive.enabled():
            where = gdrive.save("아로하", day, post["title"], files, root_name="인스타그램 게시물")
            print(f"[ok] (ko) 인스타 카드 저장: 구글 드라이브/{where}")
        elif not publishing:
            print(f"[info] (ko) 인스타 카드 (드라이브 미설정, 로컬): {out}")
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] (ko) 인스타 카드 생성 실패 ({type(exc).__name__}: {exc})")


def link_related(client, post_id: str, lang: str) -> None:
    """새 글에 관련 글 4편 링크를 넣고, 그 4편에도 새 글로 오는 링크를 다시 만든다.

    실패해도 발행 자체는 성공으로 둔다 (다음 실행이나 scripts/add_related_links.py 로 복구).
    """
    try:
        posts = related.live_posts(client)
        meta = next((p for p in posts if p["id"] == post_id), None)
        if not meta:
            print(f"[warn] ({lang}) 관련 글: 방금 올린 글을 목록에서 못 찾아 건너뜀")
            return
        targets = [post_id] + [p["id"] for p in related.pick(meta, posts)]
        n = related.refresh(client, targets, posts)
        print(f"[ok] ({lang}) 관련 글 링크 {n}편 갱신")
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] ({lang}) 관련 글 링크 실패 ({type(exc).__name__}: {exc})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--draft", action="store_true")
    ap.add_argument("--lang", choices=["ko", "en", "both"], default="both")
    ap.add_argument("--topic", default="")
    ap.add_argument("--force", action="store_true",
                    help="하루 발행 한도(MAX_POSTS_PER_DAY)를 넘겨서라도 발행")
    args = ap.parse_args()

    env = settings.Env()
    hotel = settings.hotel()
    seo = settings.seo()
    state = settings.state()
    manifest = settings.manifest()
    all_figures = settings.figures()

    today = dt.datetime.now(KST)
    month = today.month
    langs = ["ko", "en"] if args.lang == "both" else [args.lang]

    client = None
    if not args.dry_run:
        client = Blogger(env.blog_id, env.client_id, env.client_secret,
                         env.refresh_token)

    entry = {"date": f"{today:%Y-%m-%d}"}
    results = {}

    published_today = posts_on(state, entry["date"])
    for lang in langs:
        # 하루에 너무 많이 올리면 Blogger 가 스팸 블로그로 의심할 수 있다
        limited = not (args.dry_run or args.draft or args.force)
        if limited and published_today >= MAX_POSTS_PER_DAY:
            print(f"[warn] ({lang}) 오늘 이미 {published_today}편 발행 — 하루 한도 "
                  f"{MAX_POSTS_PER_DAY}편이라 건너뜁니다 (--force 로 무시 가능)")
            continue
        if (lang == "en" and args.lang == "both" and not (args.topic or args.force)
                and today.weekday() not in EN_DAYS):
            print(f"[info] (en) 오늘은 영어 글 쉬는 날 (발행 요일 {sorted(EN_DAYS)}, 0=월)")
            continue
        pool = settings.topics(lang)
        topic = choose_topic(pool, done_ids(state, lang), args.topic, month)

        # 한국어는 그날 네이버 검색량이 많은 주제를 먼저 쓴다 (기간 한정 특집·직접 지정 주제는 예외)
        if lang == "ko" and not args.topic and not (topic or {}).get("window"):
            fresh = demand.pick_topic(env, seo, pool, done_ids(state, lang), f"{today:%Y-%m-%d}")
            if fresh:
                pool = pool + [fresh]
                settings.save_topics(pool)
                topic = fresh

        if not topic and args.topic:
            print(f"[warn] ({lang}) 주제 id '{args.topic}' 가 이 언어 풀에 없어 건너뜁니다.")
            continue

        if not topic:
            print(f"[info] ({lang}) 남은 주제가 없어 Claude 로 새 주제를 생성합니다.")
            new_topics = writer.expand_topics(env, hotel, seo, pool, lang=lang)
            pool = pool + new_topics
            (settings.save_topics_en if lang == "en" else settings.save_topics)(pool)
            print(f"[info] ({lang}) 새 주제 {len(new_topics)}개 추가")
            topic = choose_topic(pool, done_ids(state, lang), "", month)

        label = topic.get("ko") or topic["en"]
        print(f"[info] ({lang}) {today:%Y-%m-%d} 주제: [{topic['cat']}] {label}")

        # 사진은 언어별로 따로 고른다 (주제가 다르므로)
        # 글 주제 장소의 실제 사진(한국관광공사)을 먼저 찾고, 나머지를 호텔 사진으로 채운다
        used_photos = used_photo_urls(state)
        group = topic_photos.match(topic)
        if group:
            kto = topic_photos.find(group, topic, lang, env.image_base, TOPIC_PER_POST, used_photos)
        else:
            kto = tour_photos.find(env.tour_key, topic_places(topic), lang, 10, used_photos)
            # 장소 사진이 한 장도 없으면 글과 안 맞는 호텔 사진만 남는다 → 쉬었다 다시 받아 본다
            for attempt in range(2):
                if kto or not env.tour_key or args.dry_run:
                    break
                print(f"::warning title=TourAPI::장소 사진 0장, 5분 뒤 다시 시도 ({attempt + 1}/2)")
                time.sleep(300)
                tour_photos.reset()
                kto = tour_photos.find(env.tour_key, topic_places(topic), lang, 10, used_photos)
        if not group and len(kto) > KTO_PER_POST:
            # 후보 10장 중 글 주제와 맞는 사진을 Claude 가 보고 고른다 (실패하면 앞에서부터)
            import anthropic
            pick = vision.choose(anthropic.Anthropic(api_key=env.anthropic_key), env.model,
                                 topic.get("ko") or topic.get("en", ""), " / ".join(topic.get("q", [])),
                                 [p["url"] for p in kto], KTO_PER_POST)
            chosen = ([pick["thumb"]] + pick["body"]) if pick else []
            kto = [kto[i] for i in chosen[:KTO_PER_POST]] or kto[:KTO_PER_POST]
        total = seo["editorial_rules"]["images_per_post"]
        usage = images.usage_counter(state)
        # 교통 주제는 호텔 사진도 외관 2장만 (객실·풍경 사진이 섞이지 않게)
        picked = (images.pick(manifest, ["exterior"], 2, usage) if group
                  else images.pick(manifest, topic["img"], max(2, total - len(kto)), usage))
        refs = images.to_refs(picked, env.image_base, lang)
        refs += tour_photos.to_refs(kto, len(refs) + 1, lang)
        print(f"[info] ({lang}) 사진: {'교통 묶음' if group else '관광공사'} {len(kto)}장 + 호텔 {len(picked)}장")

        chosen_figs = figures.pick(all_figures, topic, lang)
        fig_refs = figures.to_refs(chosen_figs, env.image_base.rsplit("/", 1)[0])
        if fig_refs:
            print(f"[info] ({lang}) 도표 {len(fig_refs)}개: "
                  f"{[f['id'] for f in chosen_figs]}")

        extra = season_note(month, lang) + facts_note(topic, lang) + scope_note(seo, lang)
        points = pick_points(hotel, state, lang)
        print(f"[info] ({lang}) 이번 글 장점: {[p['id'] for p in points]}")
        post = writer.generate(env, hotel_for_post(hotel, points, lang), seo, topic, refs, lang,
                               extra=extra, figure_refs=fig_refs)
        thumb = make_thumbnail(env, topic, post, lang, picked, used_photos | {p["url"] for p in kto},
                               f"{today:%Y-%m-%d}", args.dry_run)
        html = render.build(post, hotel, topic, refs, lang, figs=fig_refs, thumb=thumb)
        s = writer.stats(post, lang)
        print(f"[info] ({lang}) 제목: {post['title']}")
        print(f"[info] ({lang}) 분량 {s['length']:,}{s['unit']} / 호텔 언급 {s['mentions']}회"
              f" / 정의문장 {s['definitions']}개 / 소제목 {s['h2']}개 / FAQ {s['faq']}개")

        if args.dry_run:
            OUT.mkdir(exist_ok=True)
            path = OUT / f"{today:%Y-%m-%d}-{topic['id']}-{lang}.html"
            path.write_text(
                f"<!doctype html><meta charset='utf-8'>"
                f"<title>{post['title']}</title>"
                f"<div style='max-width:760px;margin:40px auto;font-family:system-ui'>"
                f"<h1>{post['title']}</h1>{html}</div>", encoding="utf-8")
            print(f"[dry-run] {path}")
            continue

        if lang not in BLOGGER_LANGS:
            # 한국어 글은 네이버·인스타 원고만 만들고 Blogger 에는 올리지 않는다
            created, url = {"id": ""}, ""
            print(f"[info] ({lang}) Blogger 발행 안 함 (BLOGGER_LANGS={','.join(sorted(BLOGGER_LANGS))})"
                  " — 네이버·인스타 원고만 만든다")
        else:
            created = client.create_post(post["title"], html, post["labels"],
                                         draft=args.draft,
                                         permalink_title=permalink_title(topic, lang))
            url = created.get("url", "")
            print(f"[ok] ({lang}) 발행: {url or '초안'}")
            if url and not args.draft:
                link_related(client, created["id"], lang)
        if lang == "ko" and not args.draft:
            save_naver_version(env, topic, post, url, picked, kto, points, f"{today:%Y-%m-%d}",
                               (thumb or {}).get("source", ""))
            save_instagram_version(env, topic, post, url, picked, kto, hotel, manifest, state,
                                   f"{today:%Y-%m-%d}")
        if not args.draft and url:
            published_today += 1
        if args.draft and created["id"]:
            settings.add_pending_title(created["id"], post["title"])

        results[lang] = {"title": post["title"], "url": url, "id": created["id"],
                         "labels": post["labels"]}
        entry[f"{lang}_topic"] = topic["id"]
        entry[f"{lang}_images"] = [p["file"] for p in picked]
        entry[f"{lang}_photos"] = [p["url"] for p in kto]
        entry[f"{lang}_points"] = [p["id"] for p in points]
        if thumb:
            entry[f"{lang}_thumb"] = thumb["url"]
        entry[lang] = results[lang]

        # 발행할 때마다 즉시 기록한다.
        # 두 언어를 다 끝낸 뒤 한 번에 저장하면, 뒤쪽에서 실패했을 때 앞서 발행한
        # 글의 기록이 사라져 다음 날 같은 주제를 또 발행하게 된다. (실제로 발생)
        # 같은 날 두 번째 실행(특집 글 추가 발행 등)이 아침 기록을 덮어쓰지 않도록
        # 이번 실행에서 만든 기록만 갱신한다.
        posts = state.setdefault("posts", [])
        if posts and posts[-1] is entry:
            pass
        else:
            posts.append(entry)
        settings.save_state(state)
        tour_photos.save_cache()
        print(f"[ok] ({lang}) 기록 저장 (누적 {len(posts)}일)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
