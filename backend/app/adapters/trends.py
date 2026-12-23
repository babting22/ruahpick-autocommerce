"""Live Trend Keyword Adapter — Naver DataLab Shopping Insight (네이버 데이터랩 쇼핑인사이트).

Fetches daily top trending shopping keywords across dropship-friendly Korean e-commerce
categories and automatically filters out trademarked brands, oversized furniture,
major white-goods appliances, custom-made/fresh-flower items, and high-return footwear/coats.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import time
from typing import Any
import urllib.parse
import urllib.request

from app.config import BASE_DIR

DATALAB_CATEGORY_RANK_URL = "https://datalab.naver.com/shoppingInsight/getCategoryKeywordRank.naver"
BANNED_KEYWORDS_PATH = BASE_DIR / "data" / "banned_keywords.json"

# (Category Display Name, Naver Shopping Category ID, Target Max Quota)
DATALAB_DROPSHIP_CATEGORIES: list[tuple[str, str, int]] = [
    ("생활/건강", "50000008", 8),
    ("가구/인테리어", "50000004", 3),
    ("디지털/가전", "50000003", 3),
    ("스포츠/레저", "50000007", 3),
    ("패션잡화", "50000001", 2),
]

# Additional major brands commonly appearing in Naver DataLab TOP 20 (beyond banned_keywords.json)
EXTRA_BRAND_EXCLUSIONS: tuple[str, ...] = (
    "생활공작소", "어그", "뉴발란스", "스케쳐스", "호카", "디스커버리", "스노우피크",
    "아이더", "K2", "코오롱", "네파", "블랙야크", "아크테릭스", "락앤락", "써모스",
    "코멕스", "테팔", "쿠쿠", "쿠첸", "위닉스", "LG", "SK매직", "코웨이", "세라젬",
    "바디프랜드", "레노버", "ASUS", "HP", "로지텍", "캐논", "고프로", "보스", "JBL",
    "마샬", "폴로", "반스", "컨버스", "프라다", "버버리", "디올", "에르메스", "몽클레어",
    "스톤아일랜드", "캐나다구스", "살로몬", "온러닝", "아식스", "미즈노", "데상트",
    "언더아머", "푸마", "휠라", "스투시", "슈프림", "카하트", "무신사", "올리브영",
    "다이소", "모던하우스", "한샘", "일룸", "시디즈", "에이스침대", "시몬스", "템퍼",
    "신일", "파세코", "경동나비엔", "귀뚜라미", "린나이", "보국", "한일",
)

# Oversized furniture, major white goods, high-ticket IT/consoles, fresh flowers, precious metals,
# custom trophies, heavy low-margin paper, and high-return size-sensitive apparel/footwear
UNSUITABLE_DROPSHIP_TERMS: tuple[str, ...] = (
    # 대형 가구 / 설치 가구
    "침대", "옷장", "식탁", "책상", "책장", "쇼파", "소파", "화장대", "서랍장",
    "매트리스", "장롱", "붙박이장", "안마의자", "흙침대", "돌침대", "식탁의자",
    "게이밍의자", "사무용의자", "리클라이너", "거실장", "TV장",
    # 대형·고가 가전 / PC / 콘솔
    "냉장고", "김치냉장고", "세탁기", "건조기", "에어컨", "노트북", "컴퓨터",
    "모니터", "태블릿", "티비", "TV", "비데", "전자레인지", "인덕션", "식기세척기",
    "스타일러", "로봇청소기", "정수기", "공기청정기", "커피머신", "오븐",
    "플레이스테이션", "엑스박스", "그래픽카드", "스마트폰", "휴대폰", "스마트워치",
    "카메라", "드론", "AI안경", "안경", "보청기",
    # 주문제작 / 생화 / 귀금속 / 초저마진 중량물 / 사이즈 반품 과다 의류·신발
    "감사패", "상패", "꽃다발", "생화", "화환", "14K", "18K", "24K", "순금",
    "금반지", "금목걸이", "돌반지", "A4용지", "복사용지",
    "패딩", "롱패딩", "코트", "점퍼", "자켓", "운동화", "등산화", "안전화",
    "방한화", "부츠", "슬리퍼", "구두", "스니커즈", "캐리어", "강아지패딩",
)

# In-memory TTL cache keyed by KST date + max_keywords
_DATALAB_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_DATALAB_CACHE_TTL_SECONDS = 6 * 3600


def _norm(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]+", "", text or "").upper()


def _load_trademark_terms() -> set[str]:
    terms: set[str] = {_norm(x) for x in EXTRA_BRAND_EXCLUSIONS if _norm(x)}
    if BANNED_KEYWORDS_PATH.exists():
        try:
            data = json.loads(BANNED_KEYWORDS_PATH.read_text(encoding="utf-8"))
            for key in ("trademarks", "prohibited_claims"):
                for kw in data.get(key, []):
                    n = _norm(str(kw))
                    if n:
                        terms.add(n)
        except Exception:
            pass
    return terms


def is_dropship_friendly_keyword(
    keyword: str,
    trademark_terms: set[str] | None = None,
) -> tuple[bool, str | None]:
    """Check whether a DataLab trending keyword is safe and practical for Korean dropshipping."""
    cleaned = (keyword or "").strip()
    norm_kw = _norm(cleaned)
    if len(norm_kw) < 2 or norm_kw.isdigit():
        return False, "너무 짧거나 숫자 전용"

    brands = trademark_terms if trademark_terms is not None else _load_trademark_terms()
    for b in brands:
        if len(b) >= 2 and b in norm_kw:
            return False, f"브랜드/상표권({b})"

    for bad in UNSUITABLE_DROPSHIP_TERMS:
        nb = _norm(bad)
        if nb and nb in norm_kw:
            return False, f"위탁 부적합 품목({bad})"

    return True, None


def _fetch_single_category_ranks(
    cat_name: str,
    cid: str,
    start_date: str,
    end_date: str,
    count: int = 20,
    timeout: int = 8,
) -> dict[str, Any]:
    """Fetch daily top shopping keywords for a single Naver DataLab category."""
    payload = urllib.parse.urlencode(
        {
            "cid": cid,
            "timeUnit": "date",
            "startDate": start_date,
            "endDate": end_date,
            "age": "",
            "gender": "",
            "device": "",
            "page": "1",
            "count": str(count),
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        DATALAB_CATEGORY_RANK_URL,
        data=payload,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
            "Referer": "https://datalab.naver.com/shoppingInsight/sCategory.naver",
            "Origin": "https://datalab.naver.com",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            ranks = body.get("ranks") or []
            keywords = [
                str(r.get("keyword") or "").strip()
                for r in ranks
                if str(r.get("keyword") or "").strip()
            ]
            return {"ok": True, "category": cat_name, "cid": cid, "keywords": keywords}
    except Exception as e:
        return {"ok": False, "category": cat_name, "cid": cid, "keywords": [], "error": str(e)}


def fetch_naver_datalab_trending_keywords(
    now_kst: datetime | None = None,
    max_keywords: int = 18,
    force_refresh: bool = False,
    timeout: int = 8,
) -> dict[str, Any]:
    """Fetch & filter live Naver DataLab Shopping Insight keywords across dropship categories.

    Returns:
      {
        "ok": bool,
        "source": "NAVER_DATALAB_LIVE" | "UNAVAILABLE",
        "date_range": "YYYY-MM-DD ~ YYYY-MM-DD",
        "keywords": [...],
        "by_category": {"생활/건강": [...], ...},
        "excluded_samples": [...],
      }
    """
    cur = now_kst or (datetime.now(timezone.utc) + timedelta(hours=9))
    end_date = (cur - timedelta(days=1)).strftime("%Y-%m-%d")
    start_date = (cur - timedelta(days=3)).strftime("%Y-%m-%d")
    date_range = f"{start_date} ~ {end_date}"
    cache_key = f"{cur.strftime('%Y-%m-%d')}:{max_keywords}"

    now_ts = time.time()
    if not force_refresh and cache_key in _DATALAB_CACHE:
        cached_ts, cached_val = _DATALAB_CACHE[cache_key]
        if now_ts - cached_ts < _DATALAB_CACHE_TTL_SECONDS:
            return cached_val

    trademark_terms = _load_trademark_terms()
    raw_results: dict[str, dict[str, Any]] = {}

    with ThreadPoolExecutor(max_workers=len(DATALAB_DROPSHIP_CATEGORIES)) as pool:
        future_map = {
            pool.submit(
                _fetch_single_category_ranks,
                cat_name,
                cid,
                start_date,
                end_date,
                20,
                timeout,
            ): cat_name
            for cat_name, cid, _quota in DATALAB_DROPSHIP_CATEGORIES
        }
        for fut in as_completed(future_map):
            cat_name = future_map[fut]
            try:
                raw_results[cat_name] = fut.result()
            except Exception as e:
                raw_results[cat_name] = {"ok": False, "category": cat_name, "keywords": [], "error": str(e)}

    selected: list[str] = []
    seen_norm: set[str] = set()
    by_category: dict[str, list[str]] = {}
    excluded_samples: list[str] = []
    any_live_ok = False

    # First pass: take up to each category's target quota
    leftover_pool: list[tuple[str, str]] = []
    for cat_name, _cid, quota in DATALAB_DROPSHIP_CATEGORIES:
        res = raw_results.get(cat_name) or {}
        if res.get("ok") and res.get("keywords"):
            any_live_ok = True
        cat_picked: list[str] = []
        for kw in res.get("keywords") or []:
            ok_kw, reason = is_dropship_friendly_keyword(kw, trademark_terms=trademark_terms)
            if not ok_kw:
                if len(excluded_samples) < 12 and kw not in excluded_samples:
                    excluded_samples.append(f"{kw}({reason})")
                continue
            nk = _norm(kw)
            if nk in seen_norm:
                continue
            if len(cat_picked) < quota and len(selected) < max_keywords:
                seen_norm.add(nk)
                cat_picked.append(kw)
                selected.append(kw)
            else:
                leftover_pool.append((cat_name, kw))
        if cat_picked:
            by_category[cat_name] = cat_picked

    # Second pass: top up to max_keywords from remaining valid DataLab keywords
    for cat_name, kw in leftover_pool:
        if len(selected) >= max_keywords:
            break
        nk = _norm(kw)
        if nk in seen_norm:
            continue
        seen_norm.add(nk)
        selected.append(kw)
        by_category.setdefault(cat_name, []).append(kw)

    result: dict[str, Any] = {
        "ok": any_live_ok and len(selected) > 0,
        "source": "NAVER_DATALAB_LIVE" if (any_live_ok and selected) else "UNAVAILABLE",
        "date_range": date_range,
        "keywords": selected,
        "by_category": by_category,
        "excluded_samples": excluded_samples,
    }
    if result["ok"]:
        _DATALAB_CACHE[cache_key] = (now_ts, result)
    return result
