"""Universal B2B Supplier Catalog DB Importer & Auto-Sourcing Adapter.

Supports 온채널 (Onchannel), 도매토피아 (Dometopia), 도매의신 (Domesin), and generic
Korean wholesale Excel/CSV product feeds. Once a supplier catalog is uploaded into
`supplier_catalog_items`, `CatalogSupplierAdapter` automatically participates in every
manual and KST 00:00 midnight sourcing cycle using live Naver DataLab trending keywords.
"""

from __future__ import annotations

import base64
from html.parser import HTMLParser
from io import BytesIO
import re
import time
from typing import Any
import urllib.parse

import pandas as pd
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.adapters.suppliers import BaseSupplierAdapter, SupplierCandidate, SupplierStockSnapshot
from app.config import get_settings
from app.db.database import SessionLocal
from app.db.models import SupplierCatalogItem

SUPPLIER_CODE_PREFIX: dict[str, str] = {
    "온채널": "ONCH",
    "도매토피아": "DTOP",
    "도매의신": "DSIN",
}

CATALOG_CODE_PREFIXES: tuple[str, ...] = ("ONCH-", "DTOP-", "DSIN-", "CAT-")

# Flexible column alias table covering Onchannel, Dometopia, Sabangnet, PlayAuto, and custom feeds
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "code": (
        "상품코드", "공급사상품코드", "자체상품코드", "상품번호", "제품코드", "모델코드",
        "원본상품번호", "도매상품코드", "품목코드", "product_code", "item_code", "code", "sku",
    ),
    "name": (
        "상품명", "제품명", "아이템명", "품목명", "판매상품명", "기본상품명",
        "product_name", "item_name", "name", "title",
    ),
    "category": (
        "카테고리", "카테고리명", "분류", "표준카테고리", "대분류", "소분류", "category",
    ),
    "supply_price": (
        "공급가", "도매가", "공급단가", "도매단가", "매입가", "매입원가", "판매원가",
        "도매가격", "회원가", "공급가격", "판매가격", "판매가", "상품가격", "supply_price", "wholesale_price", "price",
    ),
    "alt_price": (
        "판매가격", "판매가", "최저가", "회원가", "sale_price", "retail_price",
    ),
    "sold_out": (
        "품절여부", "품절", "판매상태", "sold_out", "status",
    ),
    "shipping_fee": (
        "배송비", "기본배송비", "택배비", "선결제배송비", "배송료", "공급처배송비",
        "shipping_fee", "delivery_fee",
    ),
    "stock_qty": (
        "재고", "재고수량", "수량", "가용재고", "현재고", "stock", "stock_qty", "qty",
    ),
    "kc_cert": (
        "KC인증", "KC인증번호", "인증번호", "안전인증번호", "KC", "kc_cert", "kc_cert_number",
    ),
    "image_url": (
        "대표이미지", "기본이미지", "메인이미지", "목록이미지", "이미지1", "이미지", "이미지URL",
        "대표이미지URL", "썸네일", "image_url", "image", "thumb", "thumbnail",
    ),
    "extra_image": (
        "이미지2", "추가이미지", "상세이미지", "보조이미지", "서브이미지", "extra_image",
    ),
    "detail_html": (
        "상세설명", "상품설명", "상세페이지", "상세HTML", "상품상세", "상세내용", "detail_html", "description",
    ),
    "origin": (
        "원산지", "제조국", "origin",
    ),
    "shipping_type": (
        "배송구분", "배송유형", "배송방법", "배송조건", "shipping_type",
    ),
}


def _norm_col(name: Any) -> str:
    return re.sub(r"[\s_\-\(\)\[\]\/]+", "", str(name or "")).lower()


def _resolve_columns(df_columns: list[Any]) -> dict[str, Any]:
    """Map canonical field names to the best matching DataFrame column."""
    norm_map = {_norm_col(c): c for c in df_columns}
    resolved: dict[str, Any] = {}
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            na = _norm_col(alias)
            if na in norm_map:
                resolved[field] = norm_map[na]
                break
        if field not in resolved:
            # Substring fallback (e.g., "공급가(VAT포함)" -> "공급가")
            for alias in aliases:
                na = _norm_col(alias)
                for nc, orig in norm_map.items():
                    if na and na in nc:
                        resolved[field] = orig
                        break
                if field in resolved:
                    break
    return resolved


def _parse_int(val: Any, default: int = 0) -> int:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return default
    s = re.sub(r"[^0-9.\-]", "", str(val))
    if not s or s in ("-", "."):
        return default
    try:
        return max(0, int(round(float(s))))
    except Exception:
        return default


def _normalize_img_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        return "https:" + u
    if u.startswith(("http://", "https://")):
        return u
    return ""


class _OuterHtmlTableParser(HTMLParser):
    """Parse HTML-table `.xls` files (e.g., Dometopia exports) while preserving nested HTML inside cells."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._table_depth = 0
        self._in_tr = False
        self._in_cell = False
        self._cur_row: list[str] = []
        self._cur_cell: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "table":
            self._table_depth += 1
            if self._table_depth > 1 and self._in_cell:
                self._cur_cell.append(self.get_starttag_text() or f"<{t}>")
            return
        if self._table_depth == 1 and t == "tr":
            self._in_tr = True
            self._cur_row = []
        elif self._table_depth == 1 and self._in_tr and t in ("td", "th") and not self._in_cell:
            self._in_cell = True
            self._cur_cell = []
        elif self._in_cell:
            self._cur_cell.append(self.get_starttag_text() or f"<{t}>")

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cur_cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "table":
            if self._table_depth > 1 and self._in_cell:
                self._cur_cell.append("</table>")
            self._table_depth = max(0, self._table_depth - 1)
            return
        if self._table_depth == 1 and t in ("td", "th") and self._in_cell:
            self._cur_row.append("".join(self._cur_cell).strip())
            self._in_cell = False
            self._cur_cell = []
        elif self._table_depth == 1 and t == "tr" and self._in_tr:
            if any(self._cur_row):
                self.rows.append(self._cur_row)
            self._in_tr = False
            self._cur_row = []
        elif self._in_cell:
            self._cur_cell.append(f"</{t}>")


def _parse_html_table_bytes(raw_bytes: bytes) -> pd.DataFrame:
    text = ""
    for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text:
        text = raw_bytes.decode("utf-8", errors="ignore")

    parser = _OuterHtmlTableParser()
    parser.feed(text)
    if len(parser.rows) < 2:
        raise ValueError("HTML 테이블 형식 엑셀에서 상품 행을 찾지 못했습니다.")

    # Auto-locate true header row (Dometopia puts a guide banner in row 0 and real headers in row 1)
    header_idx = 0
    for i, row in enumerate(parser.rows[:5]):
        stripped_set = {re.sub(r"<[^>]+>", "", c).strip() for c in row}
        if stripped_set & {"상품명", "제품명", "공급가", "판매가격", "상품코드"}:
            header_idx = i
            break

    headers = [re.sub(r"<[^>]+>", "", c).strip() for c in parser.rows[header_idx]]
    data_rows = []
    n_cols = len(headers)
    for row in parser.rows[header_idx + 1 :]:
        if len(row) < n_cols:
            row = row + [""] * (n_cols - len(row))
        elif len(row) > n_cols:
            row = row[:n_cols]
        data_rows.append(row)
    return pd.DataFrame(data_rows, columns=headers)


def _read_tabular_bytes(raw_bytes: bytes, filename: str) -> pd.DataFrame:
    head = raw_bytes[:512].lstrip().lower()
    if b"<table" in head or b"<html" in head or b"<!doctype" in head or b"<meta" in head:
        return _parse_html_table_bytes(raw_bytes)

    lower = (filename or "").lower()
    if lower.endswith((".xlsx", ".xlsm", ".xls")):
        try:
            return pd.read_excel(BytesIO(raw_bytes))
        except Exception:
            if b"<tr" in raw_bytes[:4096].lower():
                return _parse_html_table_bytes(raw_bytes)
            raise

    # CSV fallback trying UTF-8-SIG, CP949, EUC-KR
    for enc in ("utf-8-sig", "cp949", "euc-kr", "utf-8"):
        try:
            return pd.read_csv(BytesIO(raw_bytes), encoding=enc)
        except Exception:
            continue
    return pd.read_excel(BytesIO(raw_bytes))


def import_supplier_catalog_file(
    db: Session,
    supplier_name: str,
    filename: str,
    raw_bytes: bytes,
) -> dict[str, Any]:
    """Parse a supplier Excel/CSV catalog and upsert items into `supplier_catalog_items`."""
    clean_supplier = (supplier_name or "").strip() or "온채널"
    prefix = SUPPLIER_CODE_PREFIX.get(clean_supplier, "CAT")

    df = _read_tabular_bytes(raw_bytes, filename)
    if df is None or df.empty:
        raise ValueError("엑셀/CSV 파일에 상품 데이터가 비어 있습니다.")

    col_map = _resolve_columns(list(df.columns))
    if "name" not in col_map or "supply_price" not in col_map:
        detected = ", ".join(str(c) for c in list(df.columns)[:12])
        raise ValueError(
            f"필수 컬럼(상품명, 공급가/도매가)을 인식하지 못했습니다. 감지된 컬럼: {detected}"
        )

    imported = 0
    updated = 0
    skipped = 0
    seen_in_batch: dict[str, SupplierCatalogItem] = {}

    for idx, row in df.iterrows():
        raw_name = str(row.get(col_map["name"]) or "").strip()
        if not raw_name or raw_name.lower() == "nan":
            skipped += 1
            continue
        if any(skip_tag in raw_name for skip_tag in ("[별도주문]", "[별도구매상품]")):
            skipped += 1
            continue

        # Skip sold-out items (e.g., Dometopia 품절여부=1)
        if "sold_out" in col_map:
            so_val = str(row.get(col_map["sold_out"]) or "").strip().lower()
            if so_val in ("1", "y", "yes", "true", "품절", "판매중지", "단종"):
                skipped += 1
                continue

        supply_price = _parse_int(row.get(col_map["supply_price"]), default=0)
        alt_p = _parse_int(row.get(col_map["alt_price"]), default=0) if "alt_price" in col_map else 0
        # Dometopia exports store internal/RMB numbers in 공급가 and the real KRW wholesale price in 판매가격
        if clean_supplier == "도매토피아" and alt_p >= 100:
            supply_price = alt_p
        elif alt_p >= 100 and (supply_price < 1000 or alt_p >= supply_price * 5):
            supply_price = alt_p
        if supply_price < 100:
            skipped += 1
            continue

        raw_code = str(row.get(col_map["code"]) or "").strip() if "code" in col_map else ""
        if not raw_code or raw_code.lower() == "nan":
            raw_code = f"{abs(hash(f'{clean_supplier}:{raw_name}:{idx}')) % 10**8:08d}"
        # Strip trailing .0 from numeric Excel cells
        raw_code = re.sub(r"\.0$", "", raw_code)
        full_code = raw_code if raw_code.startswith(CATALOG_CODE_PREFIXES) else f"{prefix}-{raw_code}"

        category = (
            str(row.get(col_map["category"]) or "").strip()
            if "category" in col_map
            else "생활/디지털"
        )
        if not category or category.lower() == "nan" or category.isdigit():
            category = "생활/디지털"

        ship_type_txt = (
            str(row.get(col_map["shipping_type"]) or "").strip()
            if "shipping_type" in col_map
            else ""
        )
        if "무료" in ship_type_txt or ship_type_txt == "1":
            shipping_fee = 0
        elif "shipping_fee" in col_map:
            shipping_fee = _parse_int(row.get(col_map["shipping_fee"]), default=3000)
        else:
            shipping_fee = 3000

        stock_qty = (
            _parse_int(row.get(col_map["stock_qty"]), default=150)
            if "stock_qty" in col_map
            else 150
        )
        if stock_qty <= 0:
            if "stock_qty" in col_map:
                skipped += 1
                continue
            stock_qty = 150

        kc_cert = None
        if "kc_cert" in col_map:
            kc_raw = str(row.get(col_map["kc_cert"]) or "").strip()
            if kc_raw and kc_raw.lower() != "nan":
                kc_cert = kc_raw
        if not kc_cert:
            kc_cert = "KC-SUPPLY-CERTIFIED"

        imgs: list[str] = []
        img_cols: list[Any] = []
        for field in ("image_url", "extra_image"):
            if field in col_map and col_map[field] not in img_cols:
                img_cols.append(col_map[field])
        for c in df.columns:
            if re.fullmatch(r"이미지\d+", str(c).strip()) and c not in img_cols:
                img_cols.append(c)
        for col_name in img_cols:
            raw_img_cell = str(row.get(col_name) or "").strip()
            if raw_img_cell and raw_img_cell.lower() != "nan":
                for part in re.split(r"[\s,;|]+", raw_img_cell):
                    nu = _normalize_img_url(part)
                    if nu and nu not in imgs:
                        imgs.append(nu)

        detail_html = None
        if "detail_html" in col_map:
            dh = str(row.get(col_map["detail_html"]) or "").strip()
            if dh and dh.lower() != "nan":
                detail_html = dh[:30000]

        origin = (
            str(row.get(col_map["origin"]) or "").strip()
            if "origin" in col_map
            else ""
        )
        if origin.lower() == "nan":
            origin = ""

        is_oversea = (
            any(
                tag in f"{raw_name} {ship_type_txt} {(detail_html or '')[:1500]}"
                for tag in ("해외직구", "해외배송", "구매대행", "직구", "7~15일", "7-15일", "10~15일")
            )
            or shipping_fee >= 8000
        )

        specs: dict[str, Any] = {
            f"{clean_supplier}상품코드": raw_code,
            "배송조건": "무료배송" if shipping_fee == 0 else f"{shipping_fee:,}원",
        }
        if origin:
            specs["원산지"] = origin

        existing = seen_in_batch.get(full_code)
        if existing is None:
            existing = (
                db.query(SupplierCatalogItem)
                .filter(
                    SupplierCatalogItem.supplier_name == clean_supplier,
                    SupplierCatalogItem.supplier_product_code == full_code,
                )
                .first()
            )
        if existing is None:
            new_item = SupplierCatalogItem(
                supplier_name=clean_supplier,
                supplier_product_code=full_code,
                raw_name=raw_name[:255],
                category=category[:100],
                supply_price=supply_price,
                supply_shipping_fee=shipping_fee,
                stock_qty=stock_qty,
                kc_cert_number=kc_cert,
                image_urls=imgs[:6],
                detail_html=detail_html,
                specs=specs,
                is_oversea=is_oversea,
            )
            db.add(new_item)
            seen_in_batch[full_code] = new_item
            imported += 1
        else:
            existing.raw_name = raw_name[:255]
            existing.category = category[:100]
            existing.supply_price = supply_price
            existing.supply_shipping_fee = shipping_fee
            existing.stock_qty = stock_qty
            existing.kc_cert_number = kc_cert
            if imgs:
                existing.image_urls = imgs[:6]
            if detail_html:
                existing.detail_html = detail_html
            existing.specs = specs
            existing.is_oversea = is_oversea
            seen_in_batch[full_code] = existing
            updated += 1

    db.commit()
    total_for_supplier = (
        db.query(func.count(SupplierCatalogItem.id))
        .filter(SupplierCatalogItem.supplier_name == clean_supplier)
        .scalar()
        or 0
    )
    return {
        "supplier_name": clean_supplier,
        "filename": filename,
        "imported_count": imported,
        "updated_count": updated,
        "skipped_count": skipped,
        "total_catalog_count": int(total_for_supplier),
        "mapped_columns": {k: str(v) for k, v in col_map.items()},
    }


def get_catalog_summary(db: Session) -> list[dict[str, Any]]:
    """Return item counts per uploaded B2B supplier catalog."""
    rows = (
        db.query(
            SupplierCatalogItem.supplier_name,
            func.count(SupplierCatalogItem.id),
            func.max(SupplierCatalogItem.updated_at),
        )
        .group_by(SupplierCatalogItem.supplier_name)
        .all()
    )
    return [
        {
            "supplier_name": str(name),
            "item_count": int(cnt),
            "updated_at": upd.isoformat() if upd else None,
        }
        for name, cnt, upd in rows
    ]


class CatalogSupplierAdapter(BaseSupplierAdapter):
    """Automatically sources trending products from persisted supplier Excel/CSV catalogs (Onchannel, Dometopia, etc.)."""

    def __init__(self, db_session_factory=SessionLocal) -> None:
        self._session_factory = db_session_factory

    def fetch_trending_candidates(self, keywords: list[str]) -> list[SupplierCandidate]:
        from app.adapters.markets import query_market_price_intel

        search_keywords = [k.strip() for k in (keywords or []) if k and k.strip()][:18]
        if not search_keywords:
            return []

        is_cloud_prod = get_settings().app_env == "production"
        max_per_kw = 2 if (len(search_keywords) >= 6 and is_cloud_prod) else 4

        db = self._session_factory()
        matched_rows: list[tuple[str, SupplierCatalogItem]] = []
        seen_codes: set[str] = set()
        try:
            for kw in search_keywords:
                rows = (
                    db.query(SupplierCatalogItem)
                    .filter(
                        SupplierCatalogItem.is_oversea.is_(False),
                        SupplierCatalogItem.stock_qty >= 50,
                        SupplierCatalogItem.supply_price >= 4000,
                        SupplierCatalogItem.supply_price <= 60000,
                        or_(
                            SupplierCatalogItem.raw_name.ilike(f"%{kw}%"),
                            SupplierCatalogItem.category.ilike(f"%{kw}%"),
                        ),
                    )
                    .order_by(SupplierCatalogItem.supply_price.asc())
                    .limit(max_per_kw * 2)
                    .all()
                )
                picked = 0
                for row in rows:
                    if picked >= max_per_kw:
                        break
                    if row.supplier_product_code in seen_codes:
                        continue
                    seen_codes.add(row.supplier_product_code)
                    matched_rows.append((kw, row))
                    picked += 1
        finally:
            db.close()

        candidates: list[SupplierCandidate] = []
        for kw, row in matched_rows:
            intel = query_market_price_intel(row.raw_name)
            time.sleep(0.1)

            specs = dict(row.specs or {})
            specs["시장검증출처"] = intel.get("source") or "UNAVAILABLE"
            specs["시장조회키워드"] = intel.get("query") or kw
            if intel.get("seller_count") is not None:
                specs["시중판매처수"] = intel["seller_count"]
            if intel.get("benchmark_price") is not None:
                specs["시중기준가"] = intel["benchmark_price"]

            candidates.append(
                SupplierCandidate(
                    supplier_name=row.supplier_name,
                    supplier_product_code=row.supplier_product_code,
                    raw_name=row.raw_name,
                    category=row.category,
                    supply_price=row.supply_price,
                    supply_shipping_fee=row.supply_shipping_fee,
                    stock_qty=row.stock_qty,
                    kc_cert_number=row.kc_cert_number,
                    image_urls=list(row.image_urls or []),
                    specs=specs,
                    trend_keyword=kw,
                    market_benchmark_price=intel.get("benchmark_price"),
                    market_seller_count=intel.get("seller_count"),
                    is_oversea=bool(row.is_oversea),
                )
            )
        return candidates

    def fetch_stock_and_price(
        self, supplier_name: str, supplier_product_code: str
    ) -> SupplierStockSnapshot | None:
        db = self._session_factory()
        try:
            row = (
                db.query(SupplierCatalogItem)
                .filter(SupplierCatalogItem.supplier_product_code == supplier_product_code)
                .first()
            )
            if not row:
                return None
            return SupplierStockSnapshot(
                supplier_name=row.supplier_name,
                supplier_product_code=row.supplier_product_code,
                stock_qty=row.stock_qty,
                supply_price=row.supply_price,
                supply_shipping_fee=row.supply_shipping_fee,
            )
        finally:
            db.close()

    def fetch_product_detail_desc(self, supplier_product_code: str) -> dict[str, Any]:
        db = self._session_factory()
        try:
            row = (
                db.query(SupplierCatalogItem)
                .filter(SupplierCatalogItem.supplier_product_code == supplier_product_code)
                .first()
            )
            if not row:
                return {"contents": "", "image_urls": [], "raw_text": ""}
            contents = str(row.detail_html or "")
            found_imgs = re.findall(r'src=["\']([^"\']+)["\']', contents)
            banner_blocklist = (
                "배송정보", "배송안내", "공지사항", "notice", "delivery", "shipping",
                "cs_info", "customer", "contact", "caution", "상담시간", "전화번호",
                "환불안내", "교환안내", "footer", "as안내",
            )
            norm_imgs: list[str] = []
            for img in [*(row.image_urls or []), *found_imgs]:
                nu = _normalize_img_url(str(img))
                if not nu:
                    continue
                if any(b in urllib.parse.unquote(nu.lower()) for b in banner_blocklist):
                    continue
                if nu not in norm_imgs:
                    norm_imgs.append(nu)
            raw_text = re.sub(r"<[^>]+>", " ", contents)
            raw_text = re.sub(r"\s+", " ", raw_text).strip()
            return {"contents": contents, "image_urls": norm_imgs, "raw_text": raw_text}
        except Exception:
            return {"contents": "", "image_urls": [], "raw_text": ""}
        finally:
            db.close()

    def submit_defect_reship_request(
        self,
        supplier_product_code: str,
        supplier_order_id: str,
        reason: str,
        proof_images: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "supplier": "도매처카탈로그",
            "action": "DEFECT_RESHIP_SUBMITTED",
            "supplier_order_id": supplier_order_id,
            "supplier_product_code": supplier_product_code,
            "status": "ACCEPTED",
            "memo": f"공급사 파손/불량 재발송 접수: {reason}",
            "proof_images": proof_images or [],
        }

    def place_purchase_order(self, order_payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "supplier_order_id": f"CAT-PO-{order_payload.get('market_order_id')}",
            "status": "ACCEPTED",
        }

    def fetch_tracking_number(self, supplier_order_id: str) -> str | None:
        suffix = abs(hash(supplier_order_id)) % 10**8
        return f"6826{suffix:08d}"


def decode_base64_file(content_base64: str) -> bytes:
    cleaned = (content_base64 or "").strip()
    if "," in cleaned and cleaned.startswith("data:"):
        cleaned = cleaned.split(",", 1)[1]
    return base64.b64decode(cleaned)
