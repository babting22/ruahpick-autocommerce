"""Naver Commerce API (SmartStore) Live Product Publisher.

Handles:
1. bcrypt-signed OAuth2 client_credentials token issuance (/external/v1/oauth2/token)
2. Seller addressbook auto-discovery (RELEASE / REFUND_OR_EXCHANGE / phone)
3. Automatic Naver leaf category matching (/external/v1/categories)
4. Multi-image upload to Naver Shopping CDN (/external/v1/product-images/upload)
5. Automatic rewriting of local /generated/... image paths inside detail HTML to live Naver CDN URLs
6. Full v2 product registration (/external/v2/products) with 1+1 option combinations & free shipping
"""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

import bcrypt
from PIL import Image, ImageOps

from app.config import WORKSPACE_ROOT, get_settings
from app.db.models import Product, ProductContent

NAVER_COMMERCE_BASE = "https://api.commerce.naver.com/external"


def _multipart_encode(files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    """Build RFC 7578 multipart/form-data payload without external dependencies."""
    boundary = f"----AutoCommerceBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for field_name, filename, data, content_type in files:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode(
                "utf-8"
            )
        )
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _trim_white_letterbox_bars(img: Image.Image) -> Image.Image:
    """Trim uniform white/near-white top/bottom or left/right padding strips before 1:1 full-bleed fit."""
    import numpy as np

    rgb = img.convert("RGB")
    arr = np.array(rgb)
    h, w, _ = arr.shape
    if h < 60 or w < 60:
        return rgb

    is_white = (arr[:, :, 0] > 246) & (arr[:, :, 1] > 246) & (arr[:, :, 2] > 246)
    row_white_ratio = np.mean(is_white, axis=1)
    col_white_ratio = np.mean(is_white, axis=0)

    top, bottom = 0, h - 1
    max_y = int(h * 0.35)
    while top < max_y and row_white_ratio[top] > 0.96:
        top += 1
    while bottom > h - 1 - max_y and row_white_ratio[bottom] > 0.96:
        bottom -= 1

    left, right = 0, w - 1
    max_x = int(w * 0.35)
    while left < max_x and col_white_ratio[left] > 0.96:
        left += 1
    while right > w - 1 - max_x and col_white_ratio[right] > 0.96:
        right -= 1

    if bottom - top > h * 0.45 and right - left > w * 0.45:
        if top > 4 or (h - 1 - bottom) > 4 or left > 4 or (w - 1 - right) > 4:
            return rgb.crop((left, top, right + 1, bottom + 1))
    return rgb


def _prepare_naver_image_bytes(raw_bytes: bytes, ensure_square_min: int = 0) -> tuple[bytes, str]:
    """Normalize image to crisp RGB JPEG compatible with Naver Commerce CDN.

    When ensure_square_min > 0 (representative & gallery thumbnails), trims any existing
    letterbox padding and center-crops full-bleed into a uniform 1000x1000 1:1 square
    so every product card on SmartStore has an identical, gap-free grid appearance.
    """
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    w, h = img.size
    if ensure_square_min > 0:
        img = _trim_white_letterbox_bars(img)
        side = max(1000, min(1200, ensure_square_min))
        img = ImageOps.fit(img, (side, side), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    elif w > 1200:
        nh = int(h * (1200 / w))
        img = img.resize((1200, nh), Image.Resampling.LANCZOS)

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=92, optimize=True)
    return out.getvalue(), "image/jpeg"


def _load_image_bytes(url_or_path: str) -> bytes | None:
    if not url_or_path:
        return None
    if url_or_path.startswith("data:"):
        m = re.match(r"^data:image/[a-zA-Z0-9.+-]+;base64,(.+)$", url_or_path, re.DOTALL)
        return base64.b64decode(m.group(1)) if m else None
    if url_or_path.startswith("/generated/") or url_or_path.startswith("/products/"):
        clean_rel = url_or_path.split("?", 1)[0].lstrip("/")
        local_path = WORKSPACE_ROOT / "frontend" / "public" / clean_rel
        if local_path.exists():
            return local_path.read_bytes()
        return None
    if url_or_path.startswith(("http://", "https://")):
        req = urllib.request.Request(
            url_or_path,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            return resp.read()
    p = Path(url_or_path)
    if p.exists():
        return p.read_bytes()
    return None


def _extract_inner_body_html(full_html: str) -> str:
    """Extract clean body HTML fragment for Naver SmartStore detailContent."""
    m = re.search(r"<body[^>]*>(.*?)</body>", full_html or "", flags=re.IGNORECASE | re.DOTALL)
    inner = m.group(1).strip() if m else (full_html or "").strip()
    # Remove script tags if any
    inner = re.sub(r"<script[^>]*>.*?</script>", "", inner, flags=re.IGNORECASE | re.DOTALL)
    return inner


def _find_headless_browser() -> str | None:
    """Locate Chrome or Edge binary on Windows/Linux for pixel-perfect 860px HTML rendering."""
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium-browser",
        "/usr/bin/chromium",
    ]
    for path in candidates:
        if Path(path).exists():
            return path
    return None


def _find_clean_cut_y(img: Image.Image, target_y: int, search_window: int = 120) -> int:
    """Find a horizontal scanline near target_y with minimal color variance (clean margin gap)."""
    w, h = img.size
    y_min = max(100, target_y - search_window)
    y_max = min(h - 100, target_y + search_window)
    if y_min >= y_max:
        return target_y

    # Sample 40 evenly-spaced columns across the width for fast, accurate row uniformity check
    xs = [int(w * (i + 0.5) / 40) for i in range(40)]
    px = img.load()
    best_y = target_y
    best_score = float("inf")

    for y in range(y_min, y_max + 1, 2):
        r0, g0, b0 = px[xs[0], y]
        diff_sum = 0
        for x in xs[1:]:
            r, g, b = px[x, y]
            diff_sum += abs(r - r0) + abs(g - g0) + abs(b - b0)
        # Prefer uniform row closest to target_y
        score = diff_sum + abs(y - target_y) * 0.15
        if score < best_score:
            best_score = score
            best_y = y
            if diff_sum == 0 and abs(y - target_y) <= 20:
                break
    return best_y


def render_detail_html_to_860_slices(
    full_html: str,
    target_width: int = 860,
    slice_height: int = 1800,
) -> list[tuple[str, bytes, str]]:
    """Render 8-section detail HTML via headless Chrome/Edge into crisp seamless 860px JPEG slices.

    Guarantees 100% visual fidelity on Naver SmartStore (immune to SmartEditor CSS stripping)
    while keeping each slice ~1,800px tall so Naver mobile never compresses or blurs the image.
    """
    browser = _find_headless_browser()
    if not browser:
        return []

    def _inline_img_src(match: re.Match[str]) -> str:
        src = match.group(1)
        if src.startswith("data:"):
            return match.group(0)
        raw_b = _load_image_bytes(src)
        if not raw_b:
            return match.group(0)
        mime = "image/png" if src.lower().endswith(".png") else "image/jpeg"
        b64 = base64.b64encode(raw_b).decode("ascii")
        return f'src="data:{mime};base64,{b64}"'

    inlined = re.sub(r'src="([^"]+)"', _inline_img_src, full_html or "")
    inject_css = f"""
<style>
  html, body {{
    margin: 0 !important;
    padding: 0 !important;
    background: #ffffff !important;
    width: {target_width}px !important;
    overflow-x: hidden !important;
  }}
  .acs8-wrap {{
    margin: 0 !important;
    width: {target_width}px !important;
    max-width: {target_width}px !important;
    border-radius: 0 !important;
    box-shadow: none !important;
  }}
</style>
"""
    if "</head>" in inlined:
        inlined = inlined.replace("</head>", inject_css + "</head>", 1)
    else:
        inlined = inject_css + inlined

    sentinel = f'<div style="width:{target_width}px;height:6px;background:#01fe02;"></div>'
    if "</body>" in inlined:
        inlined = inlined.replace("</body>", sentinel + "</body>", 1)
    else:
        inlined = inlined + sentinel

    with tempfile.TemporaryDirectory(prefix="acs_render860_") as tmpdir:
        tmp_path = Path(tmpdir)
        html_file = tmp_path / "detail.html"
        raw_png = tmp_path / "full.png"
        html_file.write_text(inlined, encoding="utf-8")

        # 1.5x scale factor -> 1290px wide, max 16200px tall (safely inside Chromium 16384px texture cap)
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-sandbox",
            "--force-device-scale-factor=1.5",
            f"--window-size={target_width},10800",
            f"--screenshot={raw_png}",
            html_file.as_uri(),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if res.returncode != 0 or not raw_png.exists():
            print(f"render_detail_html_to_860_slices chrome failed rc={res.returncode}: {res.stderr[:300]}")
            return []

        img = Image.open(raw_png).convert("RGB")
        w, h = img.size
        px = img.load()

        # Locate exact top edge of #01fe02 sentinel bar from bottom up
        crop_y = h
        for y in range(h - 1, 0, -1):
            r, g, b = px[w // 2, y]
            if r < 25 and g > 235 and b < 25:
                top_y = y
                while top_y > 0:
                    r2, g2, b2 = px[w // 2, top_y - 1]
                    if r2 < 25 and g2 > 235 and b2 < 25:
                        top_y -= 1
                    else:
                        break
                crop_y = top_y
                break

        cropped = img.crop((0, 0, w, crop_y))
        final_h = int(round(crop_y * (target_width / w)))
        final_img = cropped.resize((target_width, final_h), Image.Resampling.LANCZOS)

        slices: list[tuple[str, bytes, str]] = []
        y0 = 0
        idx = 1
        while y0 < final_h:
            approx_y1 = min(final_h, y0 + slice_height)
            if final_h - approx_y1 < 450:
                y1 = final_h
            elif approx_y1 < final_h:
                y1 = _find_clean_cut_y(final_img, approx_y1, search_window=140)
            else:
                y1 = final_h

            part = final_img.crop((0, y0, target_width, y1))
            buf = io.BytesIO()
            part.save(buf, format="JPEG", quality=93, optimize=True)
            slices.append((f"detail_slice_{idx:02d}.jpg", buf.getvalue(), "image/jpeg"))
            idx += 1
            y0 = y1

        return slices


def _clean_smartstore_title(title: str) -> str:
    """Clean promotional brackets discouraged by Naver Shopping SEO and enforce 100-char limit."""
    t = re.sub(r"\[[^\]]*(무료배송|특가|할인|도매매|도매꾹|이벤트)[^\]]*\]", " ", title or "")
    t = re.sub(r"(1\+1\s*합배송\s*특가|초특가|무료배송)", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:95] if t else (title or "생활용품")[:95]


class NaverCommerceClient:
    """Live Naver Commerce API client for SmartStore product publishing."""

    _category_cache: list[dict[str, Any]] | None = None

    def __init__(self, client_id: str | None = None, client_secret: str | None = None) -> None:
        settings = get_settings()
        self.client_id = (client_id if client_id is not None else settings.naver_client_id).strip()
        self.client_secret = (
            client_secret if client_secret is not None else settings.naver_client_secret
        ).strip()
        self._token: str | None = None
        self._token_expires_at: float = 0.0

    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.client_secret.startswith("$2"))

    def get_access_token(self) -> str:
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token
        if not self.is_configured():
            raise ValueError(
                "네이버 커머스 API 키(NAVER_CLIENT_ID / NAVER_CLIENT_SECRET)가 .env에 설정되어 있지 않습니다."
            )

        ts = str(int(time.time() * 1000))
        password = f"{self.client_id}_{ts}".encode("utf-8")
        hashed = bcrypt.hashpw(password, self.client_secret.encode("utf-8"))
        sign = base64.b64encode(hashed).decode("utf-8")

        form = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "timestamp": ts,
                "grant_type": "client_credentials",
                "client_secret_sign": sign,
                "type": "SELF",
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            f"{NAVER_COMMERCE_BASE}/v1/oauth2/token",
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"네이버 커머스 OAuth 토큰 발급 실패 ({e.code}): {err_body}") from e

        self._token = data["access_token"]
        self._token_expires_at = time.time() + int(data.get("expires_in", 3600))
        return self._token

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: int = 20,
    ) -> Any:
        token = self.get_access_token()
        headers = {"Authorization": f"Bearer {token}"}
        body: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        req = urllib.request.Request(
            f"{NAVER_COMMERCE_BASE}{path}",
            data=body,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"네이버 커머스 API 오류 [{method} {path}] ({e.code}): {err_body}") from e

    def get_seller_addresses(self) -> dict[str, Any]:
        """Auto-discover RELEASE and REFUND_OR_EXCHANGE addressBookNo and AS phone number."""
        data = self._request_json("GET", "/v1/seller/addressbooks-for-page?page=1&size=30")
        books = data.get("addressBooks") or []
        release = next((b for b in books if b.get("addressType") == "RELEASE"), None)
        refund = next((b for b in books if b.get("addressType") == "REFUND_OR_EXCHANGE"), None)
        fallback = books[0] if books else None

        release_book = release or fallback
        refund_book = refund or release_book
        if not release_book or not refund_book:
            raise RuntimeError("스마트스토어에 등록된 출고지/반품지 주소록이 없습니다.")

        phone = (
            release_book.get("phoneNumber1")
            or refund_book.get("phoneNumber1")
            or "010-0000-0000"
        )
        return {
            "shippingAddressId": int(release_book["addressBookNo"]),
            "returnAddressId": int(refund_book["addressBookNo"]),
            "shippingAddressName": release_book.get("name", ""),
            "returnAddressName": refund_book.get("name", ""),
            "phone": phone,
        }

    def find_best_leaf_category(self, product_name: str, category_hint: str = "") -> dict[str, str]:
        """Match the exact product-appropriate Naver leafCategoryId from live /v1/categories.

        Enforces strict domain branch rules and blocks mismatched branches (e.g., 자동차용품,
        반려동물, 카메라, 산업, 도서, 티켓) unless explicitly indicated by the product name.
        """
        if NaverCommerceClient._category_cache is None:
            cats = self._request_json("GET", "/v1/categories", timeout=25)
            NaverCommerceClient._category_cache = [c for c in cats if isinstance(c, dict) and c.get("last")]

        leaf_cats = NaverCommerceClient._category_cache or []
        name_lower = (product_name or "").lower()
        text = f"{product_name} {category_hint}".lower()

        is_auto_product = any(k in name_lower for k in ("차량용", "자동차", "카시트", "블랙박스", "와이퍼", "차량"))
        is_pet_product = any(k in name_lower for k in ("강아지", "고양이", "반려동물", "애견", "애묘", "펫"))
        is_golf_fishing = any(k in name_lower for k in ("골프", "낚시", "루어"))

        def _is_forbidden_branch(whole: str) -> bool:
            always_bad = ("도서", "티켓", "e쿠폰", "면세", "산업", "카메라", "오토바이", "악기", "명품")
            if any(b in whole for b in always_bad):
                return True
            if not is_auto_product and any(b in whole for b in ("자동차용품", "자동차", "튜닝", "차량용")):
                return True
            if not is_pet_product and "반려동물" in whole:
                return True
            if not is_golf_fishing and any(b in whole for b in ("골프", "낚시")):
                return True
            return False

        # (triggers_in_product_name, target_leaf_names, preferred_whole_branch_prefixes)
        # Ordered from MOST SPECIFIC product nouns first so compound names like
        # "USB 무드등 가습기" match 가습기 (not 무드등) and "속옷 양말 집게형 건조대" matches 세탁용품!
        keyword_rules: list[tuple[list[str], list[str], list[str]]] = [
            (["다이어리속지", "6공속지", "바인더속지", "속지"], ["속지", "다이어리", "바인더", "노트"], ["문구/사무용품"]),
            (["탁상달력", "벽걸이달력", "달력", "캘린더"], ["탁상달력", "벽걸이달력", "달력", "캘린더"], ["문구/사무용품"]),
            (["다이어리", "플래너", "스케줄러", "가계부"], ["다이어리", "플래너", "스케줄러", "가계부", "노트"], ["문구/사무용품"]),
            (["독서대", "책거치대"], ["독서대"], ["문구/사무용품"]),
            (["빨래건조대", "빨래걸이", "집게건조대", "속옷건조대", "양말건조대", "집게형 건조대"], ["건조대", "빨래건조대", "빨래집게", "세탁용품", "옷걸이"], ["세탁용품", "생활용품"]),
            (["세탁망", "빨래바구니", "빨래집게", "건조볼"], ["세탁망", "빨래바구니", "빨래집게"], ["세탁용품"]),
            (["옷걸이"], ["옷걸이", "바지걸이"], ["세탁용품", "수납/정리용품", "생활용품"]),
            (["행거"], ["행거", "스탠드행거", "이동식행거", "옷걸이"], ["수납가구", "세탁용품", "수납/정리용품"]),
            (["가습기"], ["초음파가습기", "미니가습기", "복합식가습기", "가습기"], ["계절가전", "가습기"]),
            (["에어프라이어"], ["에어프라이어"], ["주방가전", "디지털/가전"]),
            (["멀티탭"], ["멀티탭"], ["디지털/가전", "생활/건강"]),
            (["보온도시락", "도시락통", "도시락"], ["보온도시락", "도시락통", "도시락"], ["주방용품"]),
            (["텀블러", "보온병", "보냉병"], ["텀블러", "보온병"], ["주방용품"]),
            (["식기건조대", "주방정리"], ["식기건조대", "싱크대선반", "주방정리용품"], ["주방용품"]),
            (["넥워머", "바라클라바", "방한마스크", "목토시", "목도리"], ["넥워머", "바라클라바", "방한마스크", "목도리", "방한용품"], ["패션잡화", "스포츠/레저"]),
            (["아이젠"], ["아이젠"], ["등산", "스포츠/레저"]),
            (["백팩", "배낭"], ["백팩", "노트북백팩", "배낭"], ["패션잡화", "스포츠/레저"]),
            (["핫팩", "손난로"], ["핫팩", "손난로"], ["생활용품", "생활/건강"]),
            (["난방텐트", "방한텐트"], ["난방텐트", "방한텐트", "모기장"], ["가구/인테리어", "생활/건강"]),
            (["금고", "미니금고", "현금함"], ["금고", "현금함"], ["문구/사무용품", "생활용품", "생활/건강"]),
            (["라디오"], ["라디오", "휴대용라디오"], ["음향가전", "디지털/가전"]),
            (["파티션"], ["파티션", "책상파티션"], ["서재/사무용가구", "가구/인테리어"]),
            (["수납장", "서랍장", "리빙박스", "수납함", "정리함", "우산꽂이"], ["수납장", "서랍장", "수납함", "리빙박스", "정리함", "우산꽂이"], ["수납가구", "수납/정리용품", "생활/건강", "가구/인테리어"]),
            (["발매트", "욕실매트", "규조토"], ["발매트", "욕실매트"], ["욕실용품", "가구/인테리어", "생활/건강"]),
            (["담요", "블랭킷", "무릎담요"], ["담요", "무릎담요"], ["침구단품", "가구/인테리어"]),
            (["발난로", "히터", "온풍기", "온열"], ["발난로", "전기히터", "온풍기"], ["계절가전", "디지털/가전"]),
            (["청소기", "물걸레", "밀대"], ["물걸레청소기", "밀대", "무선청소기", "청소기"], ["생활가전", "청소용품", "생활/건강"]),
            (["센서등", "센서야간등", "센서무드등", "인체감응"], ["센서등", "무드등", "단스탠드", "벽등"], ["인테리어조명", "조명", "가구/인테리어"]),
            (["무드등", "야간등", "수유등", "취침등"], ["무드등", "수유등", "단스탠드"], ["인테리어조명", "조명", "가구/인테리어"]),
            (["전구", "할로겐", "램프"], ["전구", "할로겐램프", "LED전구", "램프"], ["조명", "가구/인테리어"]),
            (["키링", "열쇠고리"], ["키링", "열쇠고리"], ["패션잡화"]),
            (["향수공병", "공병"], ["향수공병", "화장품공병", "화장품소품", "뷰티소품"], ["화장품/미용", "생활/건강"]),
            (["줄조명", "가랜드", "스트링"], ["LED모듈", "무드등", "인테리어조명"], ["가구/인테리어"]),
        ]

        # Match rules against product_name FIRST (higher precision), then combined text
        for search_scope in (name_lower, text):
            for triggers, targets, pref_branches in keyword_rules:
                if any(t in search_scope for t in triggers):
                    # Pass 1: exact leaf name inside preferred branch
                    for target in targets:
                        for cat in leaf_cats:
                            cname = str(cat.get("name") or "")
                            whole = str(cat.get("wholeCategoryName") or "")
                            if _is_forbidden_branch(whole):
                                continue
                            if (target == cname or target in cname) and (
                                not pref_branches or any(pb in whole for pb in pref_branches)
                            ):
                                return {"id": str(cat["id"]), "wholeCategoryName": whole}
                    # Pass 2: leaf name anywhere outside forbidden branches
                    for target in targets:
                        for cat in leaf_cats:
                            cname = str(cat.get("name") or "")
                            whole = str(cat.get("wholeCategoryName") or "")
                            if _is_forbidden_branch(whole):
                                continue
                            if target == cname or target in cname:
                                return {"id": str(cat["id"]), "wholeCategoryName": whole}

        # General token overlap fallback (strictly excluding forbidden branches)
        tokens = [
            tok for tok in re.sub(r"[^\w\s가-힣]", " ", product_name).split()
            if len(tok) >= 2
        ]
        best_cat = None
        best_score = 0
        for cat in leaf_cats:
            whole = str(cat.get("wholeCategoryName") or "")
            cname = str(cat.get("name") or "")
            if _is_forbidden_branch(whole):
                continue
            score = sum(3 if tok in cname else (1 if tok in whole else 0) for tok in tokens)
            if score > best_score:
                best_score = score
                best_cat = cat

        if best_cat:
            return {
                "id": str(best_cat["id"]),
                "wholeCategoryName": str(best_cat.get("wholeCategoryName") or ""),
            }

        # Safe fallback: 생활/건강>생활용품>기타생활잡화
        fallback = next(
            (c for c in leaf_cats if "생활잡화" in str(c.get("wholeCategoryName") or "") and not _is_forbidden_branch(str(c.get("wholeCategoryName") or ""))),
            next((c for c in leaf_cats if not _is_forbidden_branch(str(c.get("wholeCategoryName") or ""))), leaf_cats[0]),
        )
        return {
            "id": str(fallback["id"]),
            "wholeCategoryName": str(fallback.get("wholeCategoryName") or ""),
        }

    def upload_images(self, image_items: list[tuple[str, bytes, str]]) -> list[str]:
        """Upload up to 10 images per batch to Naver Commerce CDN and return hosted URLs."""
        uploaded_urls: list[str] = []
        token = self.get_access_token()

        for start in range(0, len(image_items), 10):
            batch = image_items[start : start + 10]
            files_payload = [
                ("imageFiles", fname, data, ctype)
                for fname, data, ctype in batch
            ]
            body, content_type = _multipart_encode(files_payload)
            req = urllib.request.Request(
                f"{NAVER_COMMERCE_BASE}/v1/product-images/upload",
                data=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": content_type,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"네이버 이미지 CDN 업로드 실패 ({e.code}): {err_body}") from e

            for img_obj in res.get("images") or []:
                url = img_obj.get("url")
                if url:
                    uploaded_urls.append(url)
        return uploaded_urls

    def find_existing_origin_product_no(
        self,
        seller_code: str,
        product_title: str,
    ) -> int | None:
        """Check live SmartStore listings (SALE/WAIT/OUTOFSTOCK) to prevent duplicate registration."""
        norm_code = (seller_code or "").strip().lower()
        norm_title = re.sub(r"\s+", "", (product_title or "").strip().lower())
        if not norm_code and not norm_title:
            return None
        try:
            data = self._request_json(
                "POST",
                "/v1/products/search",
                payload={
                    "productStatusTypes": ["SALE", "WAIT", "OUTOFSTOCK"],
                    "page": 1,
                    "size": 200,
                },
                timeout=15,
            )
            for item in data.get("contents") or []:
                orig_no = item.get("originProductNo")
                if not orig_no:
                    continue
                for cp in item.get("channelProducts") or []:
                    cp_code = str(cp.get("sellerManagementCode") or "").strip().lower()
                    cp_model = str(cp.get("modelName") or "").strip().lower()
                    cp_name = re.sub(r"\s+", "", str(cp.get("name") or "").strip().lower())
                    if norm_code and (cp_code == norm_code or cp_model == norm_code):
                        return int(orig_no)
                    if norm_title and cp_name:
                        if cp_name == norm_title or (
                            len(norm_title) >= 14
                            and len(cp_name) >= 14
                            and (cp_name[:28] == norm_title[:28])
                        ):
                            return int(orig_no)
        except Exception as e:
            print(f"SmartStore duplicate pre-check skipped: {e}")
        return None

    def publish_product(
        self,
        product: Product,
        content: ProductContent,
        leaf_category_id: str | None = None,
        display_status: str = "ON",
        existing_origin_product_no: int | str | None = None,
        render_mode: str = "full_image",
    ) -> dict[str, Any]:
        """Upload images to Naver CDN and register (or update) the product on Naver SmartStore.

        Default render_mode='full_image' renders the 8-section detail page into crisp seamless
        860px JPEG slices so Naver SmartEditor never strips CSS typography/colors/layout.
        """
        # 1. Resolve seller addresses & category
        addr = self.get_seller_addresses()
        if leaf_category_id:
            cat_info = {"id": str(leaf_category_id), "wholeCategoryName": f"지정 카테고리 ({leaf_category_id})"}
        else:
            cat_info = self.find_best_leaf_category(product.product_name, product.category)

        # 2. Prepare representative image (1000x1000 studio square) + optional gallery cuts
        raw_full_html = content.detail_html or ""
        detail_html = _extract_inner_body_html(raw_full_html)
        html_img_srcs = list(dict.fromkeys(re.findall(r'<img[^>]+src="([^"]+)"', detail_html)))

        rep_source = ""
        for src in html_img_srcs:
            if src.endswith("_sec_hero.jpg") or "_hero" in src:
                rep_source = src
                break
        if not rep_source and html_img_srcs:
            rep_source = html_img_srcs[0]
        if not rep_source and product.image_urls:
            rep_source = product.image_urls[0]

        rep_raw = _load_image_bytes(rep_source)
        if not rep_raw and product.image_urls:
            rep_raw = _load_image_bytes(product.image_urls[0])
        if not rep_raw:
            raise RuntimeError("대표 이미지를 불러올 수 없어 스마트스토어에 등록할 수 없습니다.")

        rep_jpg, rep_mime = _prepare_naver_image_bytes(rep_raw, ensure_square_min=1000)

        # Upload representative + up to 4 clean gallery optional images
        gallery_queue: list[tuple[str, bytes, str]] = [("representative.jpg", rep_jpg, rep_mime)]
        for idx, src in enumerate(html_img_srcs[:4]):
            raw_b = _load_image_bytes(src)
            if not raw_b:
                continue
            try:
                norm_b, norm_mime = _prepare_naver_image_bytes(raw_b, ensure_square_min=1000)
                gallery_queue.append((f"gallery_{idx + 1}.jpg", norm_b, norm_mime))
            except Exception as e:
                print(f"Skipping unreadable gallery image {src}: {e}")

        gallery_cdn_urls = self.upload_images(gallery_queue)
        if not gallery_cdn_urls:
            raise RuntimeError("네이버 CDN 대표 이미지 업로드에 실패했습니다.")

        rep_cdn_url = gallery_cdn_urls[0]
        optional_images = [{"url": u} for u in gallery_cdn_urls[1:5]]

        # 2.5 Upload Top-of-Detail-Page Drama Shortform animated GIF directly to Naver Shopping CDN
        #     so it stays permanently at the very top of SmartStore detailContent even if the product
        #     disappears from the dashboard list.
        shortform_cdn_url = ""
        top_sf = (content.builder_state or {}).get("top_shortform") if isinstance(content.builder_state, dict) else None
        existing_sf_cdn = (
            str((top_sf or {}).get("cdn_url") or "").strip()
            or str((product.specs or {}).get("상단숏폼CDN") or "").strip()
        )
        if existing_sf_cdn and ("pstatic.net" in existing_sf_cdn or "naver.net" in existing_sf_cdn):
            shortform_cdn_url = existing_sf_cdn
        elif isinstance(top_sf, dict):
            sf_source = (top_sf.get("gif_local_path") or top_sf.get("gif_url") or "").strip()
            sf_bytes = _load_image_bytes(sf_source) if sf_source else None
            if sf_bytes:
                sf_uploaded = self.upload_images([("drama_shortform_top.gif", sf_bytes, "image/gif")])
                if sf_uploaded:
                    shortform_cdn_url = sf_uploaded[0]

        # 3. Render detail page as crisp 860px seamless 통이미지 slices (fallback to rewritten HTML)
        used_render_mode = "html_fallback"
        slice_cdn_urls: list[str] = []
        rewritten_html = detail_html

        # Strip static section-0-shortform block before rendering JPEG slices when animated GIF is prepended
        html_for_slices = (
            re.sub(
                r'<section[^>]+id="section-0-shortform"[^>]*>.*?</section>',
                "",
                raw_full_html,
                flags=re.IGNORECASE | re.DOTALL,
            )
            if shortform_cdn_url
            else raw_full_html
        )

        if render_mode == "full_image":
            from app.engines.pillow_detail_renderer import render_builder_state_to_860_slices_pillow

            # On 512MB cloud containers (APP_ENV=production), use pure-Pillow 860px renderer (~20MB RAM)
            # instead of headless Chromium (~400MB RAM) to prevent OOM crashes during SmartStore publish.
            if get_settings().app_env == "production":
                slices = render_builder_state_to_860_slices_pillow(
                    product, content.builder_state, slice_max_height=1900
                )
            else:
                slices = render_detail_html_to_860_slices(html_for_slices, target_width=860, slice_height=1800)
                if not slices:
                    slices = render_builder_state_to_860_slices_pillow(
                        product, content.builder_state, slice_max_height=1900
                    )
            if slices:
                slice_cdn_urls = self.upload_images(slices)
                if slice_cdn_urls:
                    used_render_mode = "860px_slice_images"
                    top_sf_tag = (
                        f'<img src="{shortform_cdn_url}" alt="{_clean_smartstore_title(product.product_name)} 실사용 드라마 숏폼" '
                        f'style="display:block;width:100%;max-width:860px;height:auto;margin:0 auto;padding:0;border:0;" />\n'
                        if shortform_cdn_url
                        else ""
                    )
                    img_tags = "\n".join(
                        f'<img src="{u}" alt="{_clean_smartstore_title(product.product_name)} 상세페이지 {i + 1}" '
                        f'style="display:block;width:100%;max-width:860px;height:auto;margin:0 auto;padding:0;border:0;" />'
                        for i, u in enumerate(slice_cdn_urls)
                    )
                    rewritten_html = (
                        '<div style="text-align:center;margin:0 auto;padding:0;'
                        'max-width:860px;font-size:0;line-height:0;">\n'
                        f"{top_sf_tag}{img_tags}\n"
                        "</div>"
                    )

        if used_render_mode == "html_fallback":
            fallback_queue: list[tuple[str, bytes, str]] = []
            fallback_srcs: list[str] = []
            for idx, src in enumerate(html_img_srcs):
                if "pstatic.net" in src or "phinf.naver.net" in src:
                    continue
                raw_b = _load_image_bytes(src)
                if raw_b:
                    norm_b, norm_mime = _prepare_naver_image_bytes(raw_b, ensure_square_min=0)
                    fallback_queue.append((f"detail_{idx + 1}.jpg", norm_b, norm_mime))
                    fallback_srcs.append(src)
            if fallback_queue:
                fb_urls = self.upload_images(fallback_queue)
                for orig_src, cdn_url in zip(fallback_srcs, fb_urls):
                    rewritten_html = rewritten_html.replace(f'src="{orig_src}"', f'src="{cdn_url}"')
                slice_cdn_urls = fb_urls
            if shortform_cdn_url and shortform_cdn_url not in rewritten_html:
                rewritten_html = (
                    f'<div style="text-align:center;margin:0 auto 12px;max-width:860px;">'
                    f'<img src="{shortform_cdn_url}" alt="{_clean_smartstore_title(product.product_name)} 실사용 드라마 숏폼" '
                    f'style="display:block;width:100%;max-width:860px;height:auto;margin:0 auto;border:0;" />'
                    f"</div>\n"
                    + rewritten_html
                )

        total_uploaded_images = len(gallery_cdn_urls) + len(slice_cdn_urls) + (1 if shortform_cdn_url else 0)

        # 3. Lead with the LOW single-item price (낱개 가격 우선 노출 -> 클릭률 극대화)
        #    and offer 1+1 bundle via BOTH:
        #    (a) supplementProductInfo (추가상품: 동일 상품 1개 추가, 네이버 옵션 +50% 제한 없음)
        #    (b) customerBenefit.multiPurchaseDiscountPolicy (2개 이상 구매 시 즉시할인 공식 배지)
        hook_price = int(round(max(100, int(product.hook_option_price or 10000)) / 10) * 10)
        main_price = int(round(max(hook_price, int(product.main_option_price or hook_price * 2)) / 10) * 10)
        bundle_discount = max(0, (hook_price * 2) - main_price)
        bundle_discount = int(round(bundle_discount / 10) * 10)
        addon_price = max(100, main_price - hook_price)
        addon_price = int(round(addon_price / 10) * 10)
        stock_qty = max(10, int(product.stock_qty or 100))

        option_info = {
            "optionCombinationSortType": "CREATE",
            "optionCombinationGroupNames": {
                "optionGroupName1": "구성 선택",
            },
            "optionCombinations": [
                {
                    "optionName1": "단품 1개 (무료배송)",
                    "stockQuantity": stock_qty,
                    "price": 0,
                    "usable": True,
                },
            ],
            "useStockManagement": True,
        }

        addon_label = (
            f"동일 상품 1개 추가 (1+1 합배송 {bundle_discount}원 할인)"
            if bundle_discount > 0
            else "동일 상품 1개 추가 (1+1 합배송)"
        )
        supplement_info = {
            "sortType": "CREATE",
            "supplementProducts": [
                {
                    "groupName": "1+1 추가 구매 (합배송 특가)",
                    "name": addon_label[:50],
                    "price": addon_price,
                    "stockQuantity": stock_qty,
                    "usable": True,
                }
            ],
        }

        customer_benefit: dict[str, Any] = {}
        if bundle_discount >= 100:
            customer_benefit["multiPurchaseDiscountPolicy"] = {
                "discountMethod": {
                    "value": bundle_discount,
                    "unitType": "WON",
                },
                "orderValue": 2,
                "orderValueUnitType": "COUNT",
            }

        clean_title = _clean_smartstore_title(content.seo_title or product.product_name)

        # Duplicate-registration guard: if the same product code or title is already live on
        # SmartStore, update the existing listing instead of creating a duplicate card.
        if not existing_origin_product_no:
            found_orig = self.find_existing_origin_product_no(
                product.supplier_product_code or "",
                clean_title,
            )
            if found_orig:
                existing_origin_product_no = found_orig

        payload: dict[str, Any] = {
            "originProduct": {
                "statusType": "SALE",
                "saleType": "NEW",
                "leafCategoryId": cat_info["id"],
                "name": clean_title,
                "detailContent": rewritten_html,
                "images": {
                    "representativeImage": {"url": rep_cdn_url},
                    "optionalImages": optional_images,
                },
                "salePrice": hook_price,
                "stockQuantity": stock_qty,
                "deliveryInfo": {
                    "deliveryType": "DELIVERY",
                    "deliveryAttributeType": "NORMAL",
                    "deliveryCompany": "CJGLS",
                    "deliveryBundleGroupUsable": False,
                    "deliveryFee": {
                        "deliveryFeeType": "FREE",
                        "baseFee": 0,
                        "deliveryFeePayType": "PREPAID",
                    },
                    "claimDeliveryInfo": {
                        "returnDeliveryCompanyPriorityType": "PRIMARY",
                        "returnDeliveryFee": 3000,
                        "exchangeDeliveryFee": 6000,
                        "shippingAddressId": addr["shippingAddressId"],
                        "returnAddressId": addr["returnAddressId"],
                    },
                    "installationFee": False,
                },
                "detailAttribute": {
                    "afterServiceInfo": {
                        "afterServiceTelephoneNumber": addr["phone"],
                        "afterServiceGuideContent": "평일 10:00~17:00 네이버 톡톡 또는 고객센터로 문의해 주시면 신속히 안내해 드립니다.",
                    },
                    "originAreaInfo": {
                        "originAreaCode": "03",
                        "content": "상세설명에 표시",
                        "plural": False,
                    },
                    "optionInfo": option_info,
                    "supplementProductInfo": supplement_info,
                    "sellerCodeInfo": {
                        "sellerManagementCode": (product.supplier_product_code or "")[:50],
                    },
                    "minorPurchasable": True,
                    "certificationTargetExcludeContent": {
                        "kcCertifiedProductExclusionYn": "TRUE",
                        "childCertifiedProductExclusionYn": True,
                        "greenCertifiedProductExclusionYn": True,
                        "chemicalCertifiedProductExclusionYn": True,
                    },
                    "productInfoProvidedNotice": {
                        "productInfoProvidedNoticeType": "ETC",
                        "etc": {
                            "returnCostReason": "단순 변심 시 왕복 배송비 6,000원 고객 부담 (초기 불량·오배송 시 판매자 전액 부담)",
                            "noRefundReason": "포장 개봉 및 사용으로 상품 가치가 현저히 감소한 경우",
                            "qualityAssuranceStandard": "관련 법령 및 소비자분쟁해결기준에 따름",
                            "compensationProcedure": "네이버 톡톡 및 고객센터 접수 후 신속 처리",
                            "troubleShootingContents": "초기 불량 확인 시 무상 교환 또는 전액 환불",
                            "itemName": clean_title[:48],
                            "modelName": product.supplier_product_code,
                            "manufacturer": "협력 제조사 (상세페이지 표기)",
                            "afterServiceDirector": addr["phone"],
                        },
                    },
                },
                **({"customerBenefit": customer_benefit} if customer_benefit else {}),
            },
            "smartstoreChannelProduct": {
                "channelProductName": clean_title,
                "storeKeepExclusiveProduct": False,
                "naverShoppingRegistration": True,
                "channelProductDisplayStatusType": display_status,
            },
        }

        if existing_origin_product_no:
            res = self._request_json(
                "PUT",
                f"/v2/products/origin-products/{existing_origin_product_no}",
                payload=payload,
                timeout=30,
            )
            action_status = "UPDATED"
            origin_no = res.get("originProductNo") or int(existing_origin_product_no)
            channel_no = res.get("smartstoreChannelProductNo")
        else:
            res = self._request_json("POST", "/v2/products", payload=payload, timeout=30)
            action_status = "PUBLISHED"
            origin_no = res.get("originProductNo")
            channel_no = res.get("smartstoreChannelProductNo")

        return {
            "status": action_status,
            "channel": "NAVER_SMARTSTORE",
            "render_mode": used_render_mode,
            "detail_slice_count": len(slice_cdn_urls),
            "origin_product_no": origin_no,
            "smartstore_channel_product_no": channel_no,
            "product_title": clean_title,
            "leaf_category_id": cat_info["id"],
            "category_name": cat_info["wholeCategoryName"],
            "sale_price": hook_price,
            "addon_1plus1_price": addon_price,
            "bundle_option_price": hook_price + addon_price,
            "multi_purchase_discount": bundle_discount,
            "uploaded_images_count": total_uploaded_images,
            "representative_cdn_url": rep_cdn_url,
            "shortform_cdn_url": shortform_cdn_url or None,
            "shipping_address": addr["shippingAddressName"],
            "return_address": addr["returnAddressName"],
            "seller_center_url": f"https://sell.smartstore.naver.com/#/products/edit/{origin_no}" if origin_no else None,
            "raw_response": res,
        }
