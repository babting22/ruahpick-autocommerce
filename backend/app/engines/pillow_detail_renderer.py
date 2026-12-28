"""Ultra-Low-RAM Pure-Pillow 860px Seamless Detail-Page Slice Renderer.

Renders the 8-section `builder_state` into crisp 860px JPEG slices (~15-25 MB RAM total,
< 1.5s) using native Korean TTF/OTF fonts (NanumGothic / NotoSansCJK / Malgun Gothic),
avoiding headless Chromium OOM crashes on 512MB cloud containers (e.g., Render Free Tier).
"""

from __future__ import annotations

import gc
import io
from pathlib import Path
import re
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.db.models import Product

W = 860
PAD = 48
CONTENT_W = W - PAD * 2

# Editorial Brand Palette
BG_WHITE = (255, 255, 255)
BG_CREAM = (250, 248, 244)
BG_SOFT_BLUE = (241, 245, 249)
BG_NAVY = (15, 23, 42)
BG_WARM_CARD = (255, 251, 235)
BORDER_LIGHT = (226, 232, 240)
BORDER_WARM = (253, 230, 138)
TEXT_DARK = (15, 23, 42)
TEXT_BODY = (51, 65, 85)
TEXT_MUTED = (100, 116, 139)
ACCENT_TEAL = (15, 118, 110)
ACCENT_BLUE = (37, 99, 235)
ACCENT_GOLD = (180, 83, 9)


def _find_korean_fonts() -> tuple[str | None, str | None]:
    """Locate crisp Korean regular & bold TrueType/OpenType fonts on Linux or Windows."""
    bold_candidates = [
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
        r"C:\Windows\Fonts\malgunbd.ttf",
        r"C:\Windows\Fonts\NanumGothicBold.ttf",
    ]
    reg_candidates = [
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        r"C:\Windows\Fonts\malgun.ttf",
        r"C:\Windows\Fonts\NanumGothic.ttf",
    ]
    reg = next((p for p in reg_candidates if Path(p).exists()), None)
    bold = next((p for p in bold_candidates if Path(p).exists()), None) or reg
    return reg, bold


_FONT_CACHE: dict[tuple[bool, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    key = (bold, size)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    reg, bld = _find_korean_fonts()
    path = bld if bold else reg
    try:
        f = ImageFont.truetype(path, size=size) if path else ImageFont.load_default()
    except Exception:
        f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


def _strip_tags(text: Any) -> str:
    s = str(text or "")
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    return s.strip()


def _wrap_text(text: str, font: Any, max_width: int) -> list[str]:
    lines: list[str] = []
    for raw_para in _strip_tags(text).split("\n"):
        para = raw_para.strip()
        if not para:
            continue
        cur = ""
        for ch in para:
            trial = cur + ch
            try:
                tw = font.getlength(trial)
            except Exception:
                tw = len(trial) * 14
            if tw <= max_width or not cur:
                cur = trial
            else:
                # Prefer breaking at last space if near end
                sp = cur.rfind(" ")
                if sp > len(cur) * 0.55:
                    lines.append(cur[:sp].rstrip())
                    cur = cur[sp + 1 :] + ch
                else:
                    lines.append(cur.rstrip())
                    cur = ch
        if cur.strip():
            lines.append(cur.rstrip())
    return lines


def _draw_text_block(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    lines: list[str],
    font: Any,
    fill: tuple[int, int, int],
    line_h: int,
    align: str = "left",
    box_w: int = CONTENT_W,
) -> int:
    for line in lines:
        try:
            tw = int(font.getlength(line))
        except Exception:
            tw = len(line) * 14
        if align == "center":
            lx = x + max(0, (box_w - tw) // 2)
        elif align == "right":
            lx = x + max(0, box_w - tw)
        else:
            lx = x
        draw.text((lx, y), line, font=font, fill=fill)
        y += line_h
    return y


def _load_fitted_photo(url: str, target_w: int = W, max_h: int = 700) -> Image.Image | None:
    if not url:
        return None
    from app.adapters.naver_commerce import _load_image_bytes

    raw = _load_image_bytes(url)
    if not raw:
        return None
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        ratio = im.height / max(1, im.width)
        target_h = min(max_h, max(360, int(round(target_w * ratio))))
        return ImageOps.fit(im, (target_w, target_h), method=Image.Resampling.LANCZOS)
    except Exception:
        return None


def _render_pill(draw: ImageDraw.ImageDraw, cx: int, y: int, label: str, bg: tuple[int, int, int], fg: tuple[int, int, int]) -> int:
    f = _font(18, bold=True)
    tw = int(f.getlength(label))
    pw = tw + 36
    ph = 34
    x0 = cx - pw // 2
    draw.rounded_rectangle([x0, y, x0 + pw, y + ph], radius=17, fill=bg)
    draw.text((x0 + 18, y + 7), label, font=f, fill=fg)
    return y + ph


def _make_section_hero(product: Product, sec: dict[str, Any]) -> Image.Image:
    f_title = _font(40, bold=True)
    f_sub = _font(22, bold=False)
    f_md = _font(20, bold=False)
    f_md_lbl = _font(18, bold=True)

    eyebrow = _strip_tags(sec.get("eyebrow") or "CURATED EDITION")
    title_lines = _wrap_text(sec.get("title") or product.product_name, f_title, CONTENT_W)
    sub_lines = _wrap_text(sec.get("subtitle") or "", f_sub, CONTENT_W)
    md_lines = _wrap_text(sec.get("mdComment") or "", f_md, CONTENT_W - 48)
    photo = _load_fitted_photo(sec.get("generatedImage") or (product.image_urls or [""])[0], target_w=W, max_h=645)

    h = 64 + 34 + 24 + len(title_lines) * 54 + 18 + len(sub_lines) * 34 + 36
    if photo:
        h += photo.height + 36
    if md_lines:
        h += 44 + len(md_lines) * 32 + 44
    h += 32

    canvas = Image.new("RGB", (W, h), BG_WHITE)
    draw = ImageDraw.Draw(canvas)
    y = 56
    y = _render_pill(draw, W // 2, y, eyebrow, (240, 253, 250), ACCENT_TEAL) + 24
    y = _draw_text_block(draw, PAD, y, title_lines, f_title, TEXT_DARK, 54, align="center") + 16
    y = _draw_text_block(draw, PAD, y, sub_lines, f_sub, TEXT_MUTED, 34, align="center") + 32
    if photo:
        canvas.paste(photo, (0, y))
        y += photo.height + 36
    if md_lines:
        box_h = 34 + len(md_lines) * 32 + 32
        draw.rounded_rectangle([PAD, y, W - PAD, y + box_h], radius=18, fill=BG_CREAM, outline=BORDER_LIGHT, width=2)
        draw.text((PAD + 24, y + 20), "MD'S PICK COMMENT", font=f_md_lbl, fill=ACCENT_GOLD)
        _draw_text_block(draw, PAD + 24, y + 52, md_lines, f_md, TEXT_BODY, 32, box_w=CONTENT_W - 48)
    return canvas


def _make_section_problem(sec: dict[str, Any]) -> Image.Image:
    f_h = _font(32, bold=True)
    f_b = _font(21, bold=False)
    f_sol = _font(22, bold=True)

    title_lines = _wrap_text(sec.get("title") or "이런 불편함, 겪고 계신가요?", f_h, CONTENT_W)
    pains = [p for p in (sec.get("pains") or []) if _strip_tags(p)][:4]
    pain_wrapped = [_wrap_text(f"•  {p}", f_b, CONTENT_W - 48) for p in pains]
    sol_lines = _wrap_text(sec.get("solution") or "", f_sol, CONTENT_W - 48)
    photo = _load_fitted_photo(sec.get("generatedImage") or "", target_w=W - PAD * 2, max_h=560)

    h = 56 + 34 + 22 + len(title_lines) * 44 + 24
    for pl in pain_wrapped:
        h += len(pl) * 32 + 24
    if sol_lines:
        h += len(sol_lines) * 34 + 56
    if photo:
        h += photo.height + 40
    h += 40

    canvas = Image.new("RGB", (W, h), BG_CREAM)
    draw = ImageDraw.Draw(canvas)
    y = 52
    y = _render_pill(draw, W // 2, y, "CHECK POINT · 일상 공감", (254, 243, 199), ACCENT_GOLD) + 22
    y = _draw_text_block(draw, PAD, y, title_lines, f_h, TEXT_DARK, 44, align="center") + 24
    for pl in pain_wrapped:
        bh = len(pl) * 32 + 22
        draw.rounded_rectangle([PAD, y, W - PAD, y + bh], radius=14, fill=BG_WHITE, outline=BORDER_LIGHT, width=1)
        _draw_text_block(draw, PAD + 24, y + 12, pl, f_b, TEXT_BODY, 32, box_w=CONTENT_W - 48)
        y += bh + 12
    if sol_lines:
        y += 8
        bh = len(sol_lines) * 34 + 40
        draw.rounded_rectangle([PAD, y, W - PAD, y + bh], radius=16, fill=BG_NAVY)
        _draw_text_block(draw, PAD + 24, y + 20, sol_lines, f_sol, BG_WHITE, 34, align="center", box_w=CONTENT_W - 48)
        y += bh + 28
    if photo:
        canvas.paste(photo, (PAD, y))
    return canvas


def _make_section_checkpoints(sec: dict[str, Any]) -> Image.Image:
    f_h = _font(32, bold=True)
    f_pt = _font(17, bold=True)
    f_ct = _font(24, bold=True)
    f_cd = _font(19, bold=False)

    items = (sec.get("items") or [])[:3]
    wrapped_cards = []
    for idx, it in enumerate(items, start=1):
        t_lines = _wrap_text(it.get("title") or f"핵심 포인트 {idx}", f_ct, CONTENT_W - 56)
        d_lines = _wrap_text(it.get("desc") or "", f_cd, CONTENT_W - 56)
        wrapped_cards.append((f"POINT 0{idx}", t_lines, d_lines))

    h = 56 + 34 + 22 + 44 + 28
    for _, tl, dl in wrapped_cards:
        h += 32 + len(tl) * 34 + 10 + len(dl) * 30 + 38
    h += 32

    canvas = Image.new("RGB", (W, h), BG_WHITE)
    draw = ImageDraw.Draw(canvas)
    y = 52
    y = _render_pill(draw, W // 2, y, "WHY THIS ITEM · 핵심 강점 3가지", (239, 246, 255), ACCENT_BLUE) + 22
    y = _draw_text_block(draw, PAD, y, ["꼼꼼히 비교해도 선택하는 이유"], f_h, TEXT_DARK, 44, align="center") + 24

    for tag, tl, dl in wrapped_cards:
        ch = 26 + 26 + len(tl) * 34 + 8 + len(dl) * 30 + 22
        draw.rounded_rectangle([PAD, y, W - PAD, y + ch], radius=16, fill=BG_SOFT_BLUE, outline=BORDER_LIGHT, width=1)
        draw.text((PAD + 28, y + 20), tag, font=f_pt, fill=ACCENT_BLUE)
        cy = _draw_text_block(draw, PAD + 28, y + 48, tl, f_ct, TEXT_DARK, 34, box_w=CONTENT_W - 56) + 8
        _draw_text_block(draw, PAD + 28, cy, dl, f_cd, TEXT_BODY, 30, box_w=CONTENT_W - 56)
        y += ch + 16
    return canvas


def _make_section_story_photo(pill: str, title: str, body: str, img_url: str, bg: tuple[int, int, int]) -> Image.Image:
    f_h = _font(32, bold=True)
    f_b = _font(21, bold=False)

    t_lines = _wrap_text(title, f_h, CONTENT_W)
    b_lines = _wrap_text(body, f_b, CONTENT_W - 16)
    photo = _load_fitted_photo(img_url, target_w=W - PAD * 2, max_h=600)

    h = 56 + 34 + 22 + len(t_lines) * 44 + 18 + len(b_lines) * 34 + 32
    if photo:
        h += photo.height + 36
    h += 24

    canvas = Image.new("RGB", (W, h), bg)
    draw = ImageDraw.Draw(canvas)
    y = 52
    y = _render_pill(draw, W // 2, y, pill, (240, 253, 250), ACCENT_TEAL) + 22
    y = _draw_text_block(draw, PAD, y, t_lines, f_h, TEXT_DARK, 44, align="center") + 16
    y = _draw_text_block(draw, PAD + 8, y, b_lines, f_b, TEXT_BODY, 34, align="center", box_w=CONTENT_W - 16) + 28
    if photo:
        canvas.paste(photo, (PAD, y))
    return canvas


def _make_section_steps(pill: str, title: str, items: list[dict[str, Any]], img_url: str, bg: tuple[int, int, int]) -> Image.Image:
    f_h = _font(32, bold=True)
    f_st = _font(17, bold=True)
    f_ct = _font(22, bold=True)
    f_cd = _font(19, bold=False)

    t_lines = _wrap_text(title, f_h, CONTENT_W)
    cards = []
    for idx, it in enumerate(items[:3], start=1):
        badge = _strip_tags(it.get("step") or f"TIP 0{idx}")
        tl = _wrap_text(it.get("title") or "", f_ct, CONTENT_W - 56)
        dl = _wrap_text(it.get("desc") or "", f_cd, CONTENT_W - 56)
        cards.append((badge, tl, dl))
    photo = _load_fitted_photo(img_url, target_w=W - PAD * 2, max_h=580)

    h = 56 + 34 + 22 + len(t_lines) * 44 + 24
    if photo:
        h += photo.height + 28
    for _, tl, dl in cards:
        h += 54 + len(tl) * 32 + 6 + len(dl) * 29 + 26
    h += 32

    canvas = Image.new("RGB", (W, h), bg)
    draw = ImageDraw.Draw(canvas)
    y = 52
    y = _render_pill(draw, W // 2, y, pill, (241, 245, 249), TEXT_DARK) + 22
    y = _draw_text_block(draw, PAD, y, t_lines, f_h, TEXT_DARK, 44, align="center") + 24
    if photo:
        canvas.paste(photo, (PAD, y))
        y += photo.height + 28
    for badge, tl, dl in cards:
        ch = 44 + len(tl) * 32 + 6 + len(dl) * 29 + 20
        draw.rounded_rectangle([PAD, y, W - PAD, y + ch], radius=14, fill=BG_WHITE, outline=BORDER_LIGHT, width=1)
        draw.text((PAD + 24, y + 16), badge, font=f_st, fill=ACCENT_TEAL)
        cy = _draw_text_block(draw, PAD + 24, y + 42, tl, f_ct, TEXT_DARK, 32, box_w=CONTENT_W - 48) + 6
        _draw_text_block(draw, PAD + 24, cy, dl, f_cd, TEXT_BODY, 29, box_w=CONTENT_W - 48)
        y += ch + 14
    return canvas


def _make_section_options_reviews(product: Product, sec: dict[str, Any]) -> Image.Image:
    f_h = _font(32, bold=True)
    f_opt_t = _font(22, bold=True)
    f_price = _font(30, bold=True)
    f_sm = _font(18, bold=False)
    f_q = _font(20, bold=True)

    hook_p = int(product.hook_option_price or 0)
    main_p = int(product.main_option_price or hook_p * 2)
    disc = max(0, hook_p * 2 - main_p)

    reviews = (sec.get("items") or [])[:2]
    faqs = (sec.get("faqs") or [])[:3]
    rev_wrapped = [
        (_strip_tags(r.get("author") or "구매 고객"), _wrap_text(r.get("quote") or "", f_sm, CONTENT_W - 48))
        for r in reviews
    ]
    faq_wrapped = [
        (_wrap_text(f"Q. {fq.get('question') or ''}", f_q, CONTENT_W - 48), _wrap_text(f"A. {fq.get('answer') or ''}", f_sm, CONTENT_W - 48))
        for fq in faqs
    ]
    photo = _load_fitted_photo(sec.get("generatedImage") or "", target_w=W - PAD * 2, max_h=520)

    h = 56 + 34 + 22 + 44 + 24 + 190 + 30
    if photo:
        h += photo.height + 28
    for _, ql in rev_wrapped:
        h += 54 + len(ql) * 28 + 20
    for ql, al in faq_wrapped:
        h += len(ql) * 30 + len(al) * 28 + 38
    h += 40

    canvas = Image.new("RGB", (W, h), BG_WHITE)
    draw = ImageDraw.Draw(canvas)
    y = 52
    y = _render_pill(draw, W // 2, y, "SPECIAL BENEFIT · 단품 & 1+1 합배송 안내", (254, 243, 199), ACCENT_GOLD) + 22
    y = _draw_text_block(draw, PAD, y, ["합리적인 구성으로 선택하세요"], f_h, TEXT_DARK, 44, align="center") + 24

    # Two side-by-side option cards
    half_w = (CONTENT_W - 20) // 2
    card_h = 178
    # Card 1: 단품
    draw.rounded_rectangle([PAD, y, PAD + half_w, y + card_h], radius=16, fill=BG_SOFT_BLUE, outline=BORDER_LIGHT, width=2)
    draw.text((PAD + 24, y + 22), "옵션 1 · 단품 1개", font=f_opt_t, fill=TEXT_DARK)
    draw.text((PAD + 24, y + 62), f"{hook_p:,}원", font=f_price, fill=TEXT_DARK)
    draw.text((PAD + 24, y + 114), "전 상품 무료배송 · 가볍게 시작", font=f_sm, fill=TEXT_MUTED)
    # Card 2: 1+1
    x2 = PAD + half_w + 20
    draw.rounded_rectangle([x2, y, W - PAD, y + card_h], radius=16, fill=BG_WARM_CARD, outline=BORDER_WARM, width=2)
    draw.text((x2 + 24, y + 22), "옵션 2 · 1+1 합배송 특가", font=f_opt_t, fill=ACCENT_GOLD)
    draw.text((x2 + 24, y + 62), f"{main_p:,}원", font=f_price, fill=ACCENT_GOLD)
    draw.text((x2 + 24, y + 114), f"2개 구매 시 {disc:,}원 즉시 할인", font=f_sm, fill=TEXT_BODY)
    y += card_h + 28

    if photo:
        canvas.paste(photo, (PAD, y))
        y += photo.height + 28

    for author, ql in rev_wrapped:
        rh = 44 + len(ql) * 28 + 18
        draw.rounded_rectangle([PAD, y, W - PAD, y + rh], radius=14, fill=BG_CREAM, outline=BORDER_LIGHT, width=1)
        draw.text((PAD + 24, y + 16), f"★★★★★  {author}", font=_font(17, bold=True), fill=ACCENT_GOLD)
        _draw_text_block(draw, PAD + 24, y + 44, ql, f_sm, TEXT_BODY, 28, box_w=CONTENT_W - 48)
        y += rh + 12

    for ql, al in faq_wrapped:
        fh = len(ql) * 30 + len(al) * 28 + 28
        draw.rounded_rectangle([PAD, y, W - PAD, y + fh], radius=12, fill=BG_SOFT_BLUE)
        cy = _draw_text_block(draw, PAD + 24, y + 14, ql, f_q, TEXT_DARK, 30, box_w=CONTENT_W - 48) + 4
        _draw_text_block(draw, PAD + 24, cy, al, f_sm, TEXT_BODY, 28, box_w=CONTENT_W - 48)
        y += fh + 10
    return canvas


def _make_section_delivery(product: Product, sec: dict[str, Any]) -> Image.Image:
    f_h = _font(28, bold=True)
    f_k = _font(18, bold=True)
    f_v = _font(18, bold=False)

    rows: list[tuple[str, str]] = []
    for r in sec.get("rows") or []:
        if isinstance(r, (list, tuple)) and len(r) >= 2:
            rows.append((_strip_tags(r[0]), _strip_tags(r[1])))
        elif isinstance(r, dict):
            rows.append((_strip_tags(r.get("label") or r.get("key")), _strip_tags(r.get("value"))))
    if not rows:
        rows = [
            ("상품명", _strip_tags(product.product_name)),
            ("배송 안내", "평일 오후 2시 이전 주문 시 당일 출고 (국내 빠른배송 · 무료배송)"),
            ("교환 / 반품", "수령 후 7일 이내 신청 가능 (초기 불량·파손 시 100% 무상 교환/환불)"),
            ("고객센터", "네이버 톡톡 및 Q&A 문의 시 영업일 기준 신속 답변"),
        ]

    wrapped_rows = [(k, _wrap_text(v, f_v, CONTENT_W - 220)) for k, v in rows[:10]]
    h = 56 + 44 + 24
    for _, vl in wrapped_rows:
        h += max(1, len(vl)) * 28 + 24
    h += 48

    canvas = Image.new("RGB", (W, h), BG_CREAM)
    draw = ImageDraw.Draw(canvas)
    y = 48
    y = _draw_text_block(draw, PAD, y, ["상품 정보 및 안심 배송 · 교환 안내"], f_h, TEXT_DARK, 40, align="center") + 20

    for k, vl in wrapped_rows:
        rh = max(1, len(vl)) * 28 + 22
        draw.rectangle([PAD, y, W - PAD, y + rh], fill=BG_WHITE, outline=BORDER_LIGHT, width=1)
        draw.rectangle([PAD, y, PAD + 190, y + rh], fill=BG_SOFT_BLUE, outline=BORDER_LIGHT, width=1)
        draw.text((PAD + 16, y + 12), k[:14], font=f_k, fill=TEXT_DARK)
        _draw_text_block(draw, PAD + 206, y + 12, vl, f_v, TEXT_BODY, 28, box_w=CONTENT_W - 220)
        y += rh
    return canvas


def render_builder_state_to_860_slices_pillow(
    product: Product,
    builder_state: dict[str, Any] | None,
    slice_max_height: int = 1900,
) -> list[tuple[str, bytes, str]]:
    """Render 8-section builder_state into crisp 860px JPEG slices using pure Pillow (~20MB RAM)."""
    if not isinstance(builder_state, dict) or not builder_state.get("sections"):
        return []

    sections = builder_state["sections"]
    order = builder_state.get("sectionOrder") or [
        "hero", "problem", "checkpoints", "quality", "process", "usage", "options_reviews", "delivery"
    ]

    blocks: list[Image.Image] = []
    for key in order:
        sec = sections.get(key)
        if not isinstance(sec, dict) or not sec.get("enabled", True):
            continue
        try:
            if key == "hero":
                blocks.append(_make_section_hero(product, sec))
            elif key == "problem":
                blocks.append(_make_section_problem(sec))
            elif key == "checkpoints":
                blocks.append(_make_section_checkpoints(sec))
            elif key == "quality":
                blocks.append(
                    _make_section_story_photo(
                        "MATERIAL & QUALITY · 소재와 마감",
                        sec.get("title") or "디테일이 만드는 품질 차이",
                        sec.get("body") or "",
                        sec.get("generatedImage") or "",
                        BG_CREAM,
                    )
                )
            elif key == "process":
                blocks.append(
                    _make_section_steps(
                        "QUALITY CONTROL · 3단계 선별 공정",
                        sec.get("title") or "꼼꼼한 검수 과정을 거쳐 출고합니다",
                        sec.get("steps") or [],
                        sec.get("generatedImage") or "",
                        BG_WHITE,
                    )
                )
            elif key == "usage":
                blocks.append(
                    _make_section_steps(
                        "STYLING & USAGE · 실사용 가이드",
                        sec.get("title") or "일상 곳곳에서 이렇게 활용해 보세요",
                        sec.get("tips") or [],
                        sec.get("generatedImage") or "",
                        BG_CREAM,
                    )
                )
            elif key == "options_reviews":
                blocks.append(_make_section_options_reviews(product, sec))
            elif key == "delivery":
                blocks.append(_make_section_delivery(product, sec))
        except Exception as e:
            print(f"Pillow section render skipped ({key}): {e}")

    if not blocks:
        return []

    # Pack section blocks cleanly into <= slice_max_height JPEG slices (never splitting mid-section unless single block > max)
    slices: list[tuple[str, bytes, str]] = []
    buf_blocks: list[Image.Image] = []
    buf_h = 0

    def _flush() -> None:
        nonlocal buf_blocks, buf_h
        if not buf_blocks:
            return
        merged = Image.new("RGB", (W, buf_h), BG_WHITE)
        cy = 0
        for b in buf_blocks:
            merged.paste(b, (0, cy))
            cy += b.height
            b.close()
        out = io.BytesIO()
        merged.save(out, format="JPEG", quality=90, optimize=True, subsampling=0)
        merged.close()
        slices.append((f"detail_slice_{len(slices) + 1:02d}.jpg", out.getvalue(), "image/jpeg"))
        buf_blocks = []
        buf_h = 0

    for blk in blocks:
        if buf_blocks and buf_h + blk.height > slice_max_height:
            _flush()
        buf_blocks.append(blk)
        buf_h += blk.height
    _flush()

    gc.collect()
    return slices
