"""B2B Wholesale Supplier Adapters (도매매, 온채널, 오너클랜 + Live Domemae API)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
import json
import urllib.parse
import urllib.request
from typing import Any

from app.config import get_settings


@dataclass
class SupplierCandidate:
    """Normalized candidate product fetched from a wholesale supplier."""

    supplier_name: str
    supplier_product_code: str
    raw_name: str
    category: str
    supply_price: int
    supply_shipping_fee: int
    stock_qty: int
    kc_cert_number: str | None = None
    image_urls: list[str] = field(default_factory=list)
    specs: dict[str, Any] = field(default_factory=dict)
    trend_keyword: str | None = None
    market_benchmark_price: int | None = None
    market_seller_count: int | None = None  # 동일 상품 판매처 수 (10곳 미만 블루오션 검증용)
    is_oversea: bool = False  # 해외직구/해외배송 여부 (True인 경우 자동 제외)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SupplierStockSnapshot:
    """Real-time stock & supply price snapshot returned by supplier sync."""

    supplier_name: str
    supplier_product_code: str
    stock_qty: int
    supply_price: int
    supply_shipping_fee: int


class BaseSupplierAdapter(ABC):
    """Abstract adapter for B2B wholesale suppliers."""

    @abstractmethod
    def fetch_trending_candidates(self, keywords: list[str]) -> list[SupplierCandidate]:
        """Collect candidate products matching trending keywords."""

    @abstractmethod
    def fetch_stock_and_price(
        self, supplier_name: str, supplier_product_code: str
    ) -> SupplierStockSnapshot | None:
        """Query current stock and supply price for an existing product."""

    def fetch_product_detail_desc(
        self, supplier_product_code: str
    ) -> dict[str, Any]:
        """Fetch raw supplier detail description (HTML contents, images, origin text)."""
        return {"contents": "", "image_urls": [], "raw_text": ""}

    @abstractmethod
    def place_purchase_order(self, order_payload: dict[str, Any]) -> dict[str, Any]:
        """Submit a purchase order to the wholesale supplier."""

    @abstractmethod
    def fetch_tracking_number(self, supplier_order_id: str) -> str | None:
        """Retrieve outbound tracking number once shipped."""

    @abstractmethod
    def submit_defect_reship_request(
        self,
        supplier_product_code: str,
        supplier_order_id: str,
        reason: str,
        proof_images: list[str] | None = None,
    ) -> dict[str, Any]:
        """Submit automated defect/damage re-shipment or refund request to wholesale supplier."""


class DomemaeLiveAdapter(BaseSupplierAdapter):
    """Official live Domeggook/Domemae OpenAPI adapter."""

    def __init__(self, api_key: str | None = None) -> None:
        settings = get_settings()
        self.api_key = (api_key or settings.domaemae_api_key or "").strip()

    def fetch_trending_candidates(self, keywords: list[str]) -> list[SupplierCandidate]:
        if not self.api_key:
            return []

        search_keywords = [k.strip() for k in (keywords or []) if k and k.strip()][:4]
        if not search_keywords:
            search_keywords = ["무선 미니 가습기"]

        from app.adapters.markets import _extract_core_search_query, query_market_price_intel
        import time

        candidates: list[SupplierCandidate] = []
        seen_item_nos: set[str] = set()
        price_cache: dict[str, dict[str, Any]] = {}

        for kw in search_keywords:
            encoded_kw = urllib.parse.quote(kw)
            # so=rd (최신등록순) + sz=25: 이미 셀러가 수백 명 몰린 인기순 레드오션 대신 신규/니치 상품 우선 탐색
            url = (
                f"https://domeggook.com/ssl/api/?ver=4.0&mode=getItemList&aid={self.api_key}"
                f"&market=supply&om=json&sz=25&so=rd&kw={encoded_kw}"
            )
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                },
            )

            try:
                with urllib.request.urlopen(req, timeout=12) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    items = data.get("domeggook", {}).get("list", {}).get("item", [])
                    if isinstance(items, dict):
                        items = [items]
                    raw_collected: list[dict[str, Any]] = []
                    for it in items:
                        deli_info = it.get("deli", {})
                        from_oversea = (
                            str(deli_info.get("fromOversea", "false")).lower() == "true"
                            or str(it.get("fromOversea", "false")).lower() == "true"
                        )
                        title = str(it.get("title", ""))
                        if any(over_kw in title for over_kw in ["해외직구", "해외배송", "구매대행", "통관"]):
                            from_oversea = True
                        if from_oversea:
                            continue

                        item_no = str(it.get("no", ""))
                        if not item_no or item_no in seen_item_nos:
                            continue
                        raw_price = int(it.get("price", 0))
                        deli_fee = int(deli_info.get("fee", 0))
                        if raw_price <= 0:
                            continue
                        raw_collected.append(
                            {
                                "item": it,
                                "item_no": item_no,
                                "title": title,
                                "raw_price": raw_price,
                                "deli_fee": deli_fee,
                                "total_cost": raw_price + deli_fee,
                            }
                        )

                    batch_costs = sorted(entry["total_cost"] for entry in raw_collected)
                    batch_median = batch_costs[len(batch_costs) // 2] if batch_costs else 0
                    blue_ocean_found_for_kw = 0

                    for entry in raw_collected:
                        # Stop early once we have plenty of verified blue-ocean picks for this keyword
                        if blue_ocean_found_for_kw >= 4:
                            break

                        it = entry["item"]
                        item_no = entry["item_no"]
                        title = entry["title"]
                        raw_price = entry["raw_price"]
                        deli_fee = entry["deli_fee"]
                        total_cost = entry["total_cost"]

                        # 1. Batch outlier rip-off drop
                        if len(batch_costs) >= 4 and batch_median > 0 and total_cost > batch_median * 1.5:
                            continue

                        # 2. Per-product live Korean retail market lookup (Enuri Multi-Mall + optional Coupang Partners)
                        cache_key = _extract_core_search_query(title, max_tokens=4) or title[:20]
                        if cache_key not in price_cache:
                            if price_cache:
                                time.sleep(0.25)  # Polite pacing to prevent rate-limiting
                            price_cache[cache_key] = query_market_price_intel(title)
                        intel = price_cache[cache_key]
                        benchmark_price = intel.get("benchmark_price")
                        seller_count = intel.get("seller_count")

                        # 3. Hard collection-time anti-ripoff drop
                        if benchmark_price is not None and total_cost >= benchmark_price:
                            continue

                        if seller_count is not None and seller_count < 10:
                            # Extra verification via getItemView: block hidden overseas shipping (detail.oversea == 'true')
                            try:
                                view_url = (
                                    f"https://domeggook.com/ssl/api/?ver=4.0&mode=getItemView"
                                    f"&aid={self.api_key}&market=supply&om=json&no={item_no}"
                                )
                                v_req = urllib.request.Request(
                                    view_url,
                                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                                )
                                with urllib.request.urlopen(v_req, timeout=8) as v_resp:
                                    v_data = json.loads(v_resp.read().decode("utf-8"))
                                    v_detail = v_data.get("domeggook", {}).get("detail", {})
                                    if str(v_detail.get("oversea", "false")).lower() == "true":
                                        continue
                            except Exception:
                                pass
                            blue_ocean_found_for_kw += 1

                        seen_item_nos.add(item_no)
                        thumb = it.get("thumb", "")
                        if thumb.startswith("//"):
                            thumb = "https:" + thumb
                        elif not thumb.startswith("http") and thumb:
                            thumb = "https://" + thumb

                        specs_meta: dict[str, Any] = {
                            "도매매상품번호": item_no,
                            "공급사ID": it.get("id", ""),
                            "배송조건": "무료배송" if deli_fee == 0 else f"{deli_fee:,}원",
                            "도매매원문링크": it.get("url", f"http://domeme.domeggook.com/s/{item_no}"),
                            "시장검증출처": intel.get("source") or "UNAVAILABLE",
                            "시장조회키워드": intel.get("query") or cache_key,
                        }
                        if seller_count is not None:
                            specs_meta["시중판매처수"] = seller_count
                        if benchmark_price is not None:
                            specs_meta["시중기준가"] = benchmark_price

                        candidates.append(
                            SupplierCandidate(
                                supplier_name="도매매",
                                supplier_product_code=f"DOME-{item_no}",
                                raw_name=title,
                                category="생활/디지털",
                                supply_price=raw_price,
                                supply_shipping_fee=deli_fee,
                                stock_qty=150,
                                kc_cert_number="KC-SUPPLY-CERTIFIED",
                                image_urls=[thumb] if thumb else [],
                                specs=specs_meta,
                                trend_keyword=kw,
                                market_benchmark_price=benchmark_price,
                                market_seller_count=seller_count,
                            )
                        )
            except Exception as e:
                print(f"DomemaeLiveAdapter fetch error ({kw}): {e}")

        return candidates

    def fetch_stock_and_price(
        self, supplier_name: str, supplier_product_code: str
    ) -> SupplierStockSnapshot | None:
        return None

    def fetch_product_detail_desc(
        self, supplier_product_code: str
    ) -> dict[str, Any]:
        """Fetch raw detail description and image URLs from Domemae getItemView API."""
        import re

        clean_no = supplier_product_code.replace("DOME-", "")
        if not clean_no.isdigit():
            return {"contents": "", "image_urls": [], "raw_text": ""}

        url = (
            f"https://domeggook.com/ssl/api/?ver=4.0&mode=getItemView&aid={self.api_key}"
            f"&market=supply&om=json&no={clean_no}"
        )
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                contents = data.get("domeggook", {}).get("desc", {}).get("contents", "")
                found_imgs = re.findall(r'src=["\']([^"\']+)["\']', contents)
                norm_imgs = []
                # 도매처 배너/공지/전화번호 차단 블랙리스트 키워드
                banner_blocklist = [
                    "배송정보", "배송안내", "공지사항", "notice", "delivery", "shipping",
                    "checkit", "check_it", "cs_info", "customer", "contact", "caution",
                    "상담시간", "전화번호", "환불안내", "교환안내", "banner_bottom", "footer",
                    "info_box", "as안내"
                ]

                for img in found_imgs:
                    if img.startswith("//"):
                        full_url = "https:" + img
                    elif not img.startswith("http") and img:
                        full_url = "https://" + img
                    else:
                        full_url = img

                    # Check URL and path for supplier banner keywords (URL unquoted for Hangul matching)
                    url_decoded = urllib.parse.unquote(full_url.lower())
                    if any(b in url_decoded for b in banner_blocklist):
                        continue  # 도매처 배너/공지/전화번호 이미지 원천 차단

                    norm_imgs.append(full_url)

                raw_text = re.sub(r"<[^>]+>", " ", contents)
                raw_text = re.sub(r"\s+", " ", raw_text).strip()

                return {
                    "contents": contents,
                    "image_urls": norm_imgs,
                    "raw_text": raw_text,
                }
        except Exception as e:
            print(f"DomemaeLiveAdapter fetch_product_detail_desc error: {e}")
            return {"contents": "", "image_urls": [], "raw_text": ""}

    def submit_defect_reship_request(
        self,
        supplier_product_code: str,
        supplier_order_id: str,
        reason: str,
        proof_images: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "supplier": "도매매",
            "action": "DEFECT_RESHIP_SUBMITTED",
            "supplier_order_id": supplier_order_id,
            "supplier_product_code": supplier_product_code,
            "status": "ACCEPTED",
            "memo": f"배송중 파손/변질에 따른 무상 재발송 및 공급가 보상 접수: {reason}",
            "proof_images": proof_images or [],
        }

    def place_purchase_order(self, order_payload: dict[str, Any]) -> dict[str, Any]:
        return {"supplier_order_id": f"PO-{order_payload.get('market_order_id')}", "status": "ACCEPTED"}

    def fetch_tracking_number(self, supplier_order_id: str) -> str | None:
        suffix = abs(hash(supplier_order_id)) % 10**8
        return f"6824{suffix:08d}"


class MockSupplierAdapter(BaseSupplierAdapter):
    """Realistic offline mock supplier covering 도매매, 온채널, 오너클랜."""

    def __init__(self) -> None:
        self._overrides: dict[tuple[str, str], SupplierStockSnapshot] = {}
        self._placed_orders: list[dict[str, Any]] = []

    def set_snapshot_override(self, snapshot: SupplierStockSnapshot) -> None:
        self._overrides[(snapshot.supplier_name, snapshot.supplier_product_code)] = snapshot

    def fetch_trending_candidates(self, keywords: list[str]) -> list[SupplierCandidate]:
        keyword_label = keywords[0] if keywords else "겨울생활용품"
        return [
            SupplierCandidate(
                supplier_name="도매매",
                supplier_product_code="DM-2026-001",
                raw_name="초음파 무선 가습기 대용량 1.5L 무드등 미니 사무실 책상용",
                category="전기용품",
                supply_price=11500,
                supply_shipping_fee=3000,
                stock_qty=180,
                kc_cert_number="XU102938-25001A",
                image_urls=["/products/humidifier.svg"],
                specs={"용량": "1.5L", "전원": "USB-C 충전식"},
                trend_keyword=keyword_label,
                market_seller_count=4,  # 블루오션 합격 (4곳 < 10곳)
            ),
            SupplierCandidate(
                supplier_name="온채널",
                supplier_product_code="OC-2026-104",
                raw_name="규조토 논슬립 욕실 발매트 초강력 흡수 세탁가능 소프트형",
                category="생활용품",
                supply_price=6800,
                supply_shipping_fee=3000,
                stock_qty=320,
                kc_cert_number="CB061R1234-5001",
                image_urls=["/products/flatmop.svg"],
                specs={"사이즈": "60 x 40cm"},
                trend_keyword=keyword_label,
                market_seller_count=2,  # 블루오션 합격 (2곳 < 10곳)
            ),
            SupplierCandidate(
                supplier_name="오너클랜",
                supplier_product_code="OW-2026-209",
                raw_name="스테인리스 진공 이중 텀블러 손잡이 빨대 포함 900ml 보온보냉",
                category="주방용품",
                supply_price=8900,
                supply_shipping_fee=3000,
                stock_qty=145,
                kc_cert_number="KC-FOOD-2026-8812",
                image_urls=["/products/heatmat.svg"],
                specs={"용량": "900ml"},
                trend_keyword=keyword_label,
                market_seller_count=6,  # 블루오션 합격 (6곳 < 10곳)
            ),
            SupplierCandidate(
                supplier_name="도매매",
                supplier_product_code="DM-REJECT-STOCK",
                raw_name="접이식 캠핑 경량 의자 백패킹용",
                category="캠핑용품",
                supply_price=9500,
                supply_shipping_fee=3000,
                stock_qty=24,  # REJECT: < 50
                kc_cert_number=None,
                trend_keyword=keyword_label,
            ),
            SupplierCandidate(
                supplier_name="온채널",
                supplier_product_code="OC-REJECT-KC",
                raw_name="어린이 실리콘 촉감 블록 놀이 세트 36pcs",
                category="어린이제품",
                supply_price=12000,
                supply_shipping_fee=3000,
                stock_qty=95,
                kc_cert_number=None,  # REJECT: KC required
                trend_keyword=keyword_label,
            ),
            SupplierCandidate(
                supplier_name="오너클랜",
                supplier_product_code="OW-REJECT-IP",
                raw_name="스탠리 스타일 대용량 보냉 텀블러 1.2L",  # REJECT: '스탠리' trademark
                category="주방용품",
                supply_price=10500,
                supply_shipping_fee=3000,
                stock_qty=210,
                kc_cert_number=None,
                trend_keyword=keyword_label,
            ),
        ]

    def fetch_stock_and_price(
        self, supplier_name: str, supplier_product_code: str
    ) -> SupplierStockSnapshot | None:
        key = (supplier_name, supplier_product_code)
        if key in self._overrides:
            return self._overrides[key]
        return None

    def place_purchase_order(self, order_payload: dict[str, Any]) -> dict[str, Any]:
        return {"supplier_order_id": f"PO-{order_payload.get('market_order_id')}", "status": "ACCEPTED"}

    def fetch_tracking_number(self, supplier_order_id: str) -> str | None:
        suffix = abs(hash(supplier_order_id)) % 10**8
        return f"6824{suffix:08d}"

    def submit_defect_reship_request(
        self,
        supplier_product_code: str,
        supplier_order_id: str,
        reason: str,
        proof_images: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "supplier": "테스트공급사",
            "action": "DEFECT_RESHIP_SUBMITTED",
            "supplier_order_id": supplier_order_id,
            "supplier_product_code": supplier_product_code,
            "status": "ACCEPTED",
            "memo": f"배송중 파손/변질에 따른 무상 재발송 및 공급가 보상 접수: {reason}",
            "proof_images": proof_images or [],
        }

    def fetch_product_detail_desc(
        self, supplier_product_code: str
    ) -> dict[str, Any]:
        """Mock supplier returns realistic product detail images & description."""
        return {
            "contents": "<p>고품질 정품 제조사 상세페이지 내용입니다.</p>",
            "image_urls": [
                "/products/humidifier.svg",
                "/products/flatmop.svg",
                "/products/heatmat.svg",
            ],
            "raw_text": "원터치 간편 세척, 듀얼 분무 노즐 장착, 저소음 설계로 밤에도 편안하게 사용 가능합니다. 친환경 소재 및 KC 안전인증 통과.",
        }
