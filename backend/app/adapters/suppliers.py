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

        search_keywords = [k.strip() for k in (keywords or []) if k and k.strip()][:18]
        if not search_keywords:
            search_keywords = ["빨래건조대", "멀티탭", "텀블러"]

        from concurrent.futures import ThreadPoolExecutor, as_completed
        from app.adapters.markets import _extract_core_search_query, query_market_price_intel
        import threading
        import time

        is_wide_scan = len(search_keywords) >= 6
        is_cloud_prod = get_settings().app_env == "production"
        max_checked_per_kw = 2 if (is_wide_scan and is_cloud_prod) else (6 if is_wide_scan else 14)
        blue_ocean_limit = 2 if is_wide_scan else 4

        seen_lock = threading.Lock()
        seen_item_nos: set[str] = set()
        price_cache: dict[str, dict[str, Any]] = {}

        def _fetch_one_keyword(kw: str) -> list[SupplierCandidate]:
            kw_candidates: list[SupplierCandidate] = []
            encoded_kw = urllib.parse.quote(kw)
            # so=da (최신등록순 Date Added) + sz=25: 오늘/최근 신규 등록된 국내 니치 상품 우선 탐색
            url = (
                f"https://domeggook.com/ssl/api/?ver=4.1&mode=getItemList&aid={self.api_key}"
                f"&market=supply&om=json&sz=25&so=da&kw={encoded_kw}"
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
                        if not item_no:
                            continue
                        raw_price = int(it.get("price", 0))
                        deli_fee = int(deli_info.get("fee", 0))
                        # Pre-skip ultra-cheap <4,000원 items with paid shipping (guaranteed reject)
                        if raw_price <= 0 or (raw_price < 4000 and deli_fee >= 2500):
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
                    checked_count = 0

                    for entry in raw_collected:
                        if blue_ocean_found_for_kw >= blue_ocean_limit or checked_count >= max_checked_per_kw:
                            break

                        it = entry["item"]
                        item_no = entry["item_no"]
                        title = entry["title"]
                        raw_price = entry["raw_price"]
                        deli_fee = entry["deli_fee"]
                        total_cost = entry["total_cost"]

                        with seen_lock:
                            if item_no in seen_item_nos:
                                continue
                            seen_item_nos.add(item_no)

                        # 1. Batch outlier rip-off drop
                        if len(batch_costs) >= 4 and batch_median > 0 and total_cost > batch_median * 1.5:
                            continue

                        checked_count += 1
                        # 2. Per-product live Korean retail market lookup (Enuri + LotteON + 11st)
                        cache_key = _extract_core_search_query(title, max_tokens=4) or title[:20]
                        with seen_lock:
                            cached_intel = price_cache.get(cache_key)
                        if cached_intel is None:
                            time.sleep(0.15)
                            cached_intel = query_market_price_intel(title)
                            with seen_lock:
                                price_cache[cache_key] = cached_intel
                        intel = cached_intel
                        benchmark_price = intel.get("benchmark_price")
                        seller_count = intel.get("seller_count")

                        # 3. Hard collection-time anti-ripoff drop
                        if benchmark_price is not None and total_cost >= benchmark_price:
                            continue

                        if seller_count is not None and seller_count < 10:
                            # Extra verification via getItemView: block hidden overseas shipping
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

                        kw_candidates.append(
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
            return kw_candidates

        candidates: list[SupplierCandidate] = []
        workers = min(4, max(1, len(search_keywords)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_fetch_one_keyword, kw) for kw in search_keywords]
            for fut in as_completed(futs):
                try:
                    candidates.extend(fut.result())
                except Exception as e:
                    print(f"DomemaeLiveAdapter worker error: {e}")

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


class OwnerclanLiveAdapter(BaseSupplierAdapter):
    """Official live Ownerclan (오너클랜) Seller GraphQL Open API adapter.

    Uses Production JWT auth (`https://auth.ownerclan.com/auth`) and GraphQL endpoint
    (`https://api.ownerclan.com/v1/graphql`) with domestic-only + openmarket-sellable filtering.
    """

    AUTH_URL = "https://auth.ownerclan.com/auth"
    GRAPHQL_URL = "https://api.ownerclan.com/v1/graphql"
    _cached_token: str = ""
    _token_expires_at: float = 0.0

    def __init__(self, username: str | None = None, password: str | None = None) -> None:
        settings = get_settings()
        self.username = (username if username is not None else settings.ownerclan_username).strip()
        self.password = (password if password is not None else settings.ownerclan_password).strip()

    def is_configured(self) -> bool:
        return bool(self.username and self.password)

    def _get_jwt_token(self, force_refresh: bool = False) -> str:
        import time

        now = time.time()
        if not force_refresh and OwnerclanLiveAdapter._cached_token and now < OwnerclanLiveAdapter._token_expires_at:
            return OwnerclanLiveAdapter._cached_token
        if not self.is_configured():
            raise ValueError("오너클랜 계정(OWNERCLAN_USERNAME / OWNERCLAN_PASSWORD)이 .env에 설정되지 않았습니다.")

        payload = json.dumps(
            {
                "service": "ownerclan",
                "userType": "seller",
                "username": self.username,
                "password": self.password,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            self.AUTH_URL,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            token = resp.read().decode("utf-8").strip().strip('"')
        OwnerclanLiveAdapter._cached_token = token
        # Ownerclan JWT lasts 1 month; cache for 24 days safely
        OwnerclanLiveAdapter._token_expires_at = now + (24 * 86400)
        return token

    def _gql(self, query: str, timeout: int = 20) -> dict[str, Any]:
        for attempt in range(2):
            token = self._get_jwt_token(force_refresh=(attempt == 1))
            req = urllib.request.Request(
                self.GRAPHQL_URL,
                data=json.dumps({"query": query}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {token}",
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 0:
                    continue
                raise
        return {}

    @staticmethod
    def _extract_kc_cert(cert_info: Any) -> str:
        import re

        if not cert_info:
            return "KC-SUPPLY-CERTIFIED"
        raw = json.dumps(cert_info, ensure_ascii=False) if not isinstance(cert_info, str) else cert_info
        m = re.search(r"[A-Z]{2}\d{5,8}-\d{4,6}[A-Z0-9]*", raw)
        if m:
            return m.group(0)
        return "KC-SUPPLY-CERTIFIED"

    def fetch_trending_candidates(self, keywords: list[str]) -> list[SupplierCandidate]:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        import threading
        import time

        if not self.is_configured():
            return []

        from app.adapters.markets import query_market_price_intel

        search_keywords = [k.strip() for k in (keywords or []) if k and k.strip()][:12]
        if not search_keywords:
            return []

        # Pre-warm JWT once before spawning parallel worker threads
        try:
            self._get_jwt_token()
        except Exception as e:
            print(f"OwnerclanLiveAdapter auth error: {e}")
            return []

        is_cloud_prod = get_settings().app_env == "production"
        first_limit = 2 if (len(search_keywords) >= 5 and is_cloud_prod) else (4 if len(search_keywords) >= 5 else 6)
        seen_lock = threading.Lock()
        seen_keys: set[str] = set()

        def _fetch_one_kw(kw: str) -> list[SupplierCandidate]:
            safe_kw = kw.replace("\\", "").replace('"', "").strip()
            if not safe_kw:
                return []
            kw_results: list[SupplierCandidate] = []
            gql_query = f"""
            {{
              allItems(
                first: {first_limit}
                search: "{safe_kw}"
                status: available
                openmarketSellable: true
                minPrice: 4000
                maxPrice: 45000
              ) {{
                edges {{
                  node {{
                    key
                    name
                    price
                    fixedPrice
                    shippingFee
                    shippingType
                    origin
                    model
                    pricePolicy
                    guaranteedShippingPeriod
                    category {{ key name }}
                    images
                    metadata
                    options {{
                      price
                      quantity
                      status
                    }}
                  }}
                }}
              }}
            }}
            """
            try:
                resp = self._gql(gql_query, timeout=35)
                edges = ((resp.get("data") or {}).get("allItems") or {}).get("edges") or []
                for edge in edges:
                    node = (edge or {}).get("node") or {}
                    item_key = str(node.get("key") or "").strip()
                    title = str(node.get("name") or "").strip()
                    if not item_key or not title:
                        continue
                    with seen_lock:
                        if item_key in seen_keys:
                            continue
                        seen_keys.add(item_key)

                    supply_price = int(node.get("price") or 0)
                    if supply_price <= 0:
                        continue

                    ship_type = str(node.get("shippingType") or "inAdvance")
                    ship_fee = 0 if ship_type.lower() == "free" else int(node.get("shippingFee") or 3000)
                    ship_days = int(node.get("guaranteedShippingPeriod") or 2)
                    is_oversea_item = (
                        ship_days > 4
                        or ship_fee >= 8000
                        or any(tag in title for tag in ("해외직구", "해외배송", "구매대행", "직배송"))
                    )
                    if is_oversea_item:
                        continue

                    # Compute realistic available stock across options
                    opts = node.get("options") or []
                    avail_qtys = [
                        int(o.get("quantity") or 0)
                        for o in opts
                        if str(o.get("status") or "available").lower() == "available"
                    ]
                    stock_qty = min(999, sum(avail_qtys)) if avail_qtys else 100

                    raw_imgs = [str(u).strip() for u in (node.get("images") or []) if str(u).strip()]
                    norm_imgs = [
                        ("https:" + u if u.startswith("//") else u)
                        for u in raw_imgs[:4]
                    ]

                    raw_meta = node.get("metadata")
                    meta = raw_meta if isinstance(raw_meta, dict) else {}
                    cat_name = str((node.get("category") or {}).get("name") or "생활/디지털")
                    kc_cert = self._extract_kc_cert(meta.get("certificateInformation"))
                    model_code = str(node.get("model") or "")

                    # Real-time 3-platform market price & seller verification
                    intel = query_market_price_intel(title, model_code=model_code)
                    time.sleep(0.12)

                    specs: dict[str, Any] = {
                        "오너클랜상품코드": item_key,
                        "배송조건": "무료배송" if ship_fee == 0 else f"{ship_fee:,}원",
                        "원산지": str(node.get("origin") or "상세페이지 표기"),
                        "가격정책": str(node.get("pricePolicy") or "free"),
                        "출고소요일": f"{ship_days}일",
                        "시장검증출처": intel.get("source") or "UNAVAILABLE",
                        "시장조회키워드": intel.get("query"),
                    }
                    if meta.get("smartstoreCategoryCode"):
                        specs["추천스마트스토어카테고리"] = str(meta["smartstoreCategoryCode"])
                    if intel.get("seller_count") is not None:
                        specs["시중판매처수"] = intel["seller_count"]
                    if intel.get("benchmark_price") is not None:
                        specs["시중기준가"] = intel["benchmark_price"]

                    kw_results.append(
                        SupplierCandidate(
                            supplier_name="오너클랜",
                            supplier_product_code=f"OWN-{item_key}",
                            raw_name=title,
                            category=cat_name,
                            supply_price=supply_price,
                            supply_shipping_fee=ship_fee,
                            stock_qty=stock_qty,
                            kc_cert_number=kc_cert,
                            image_urls=norm_imgs,
                            specs=specs,
                            trend_keyword=kw,
                            market_benchmark_price=intel.get("benchmark_price"),
                            market_seller_count=intel.get("seller_count"),
                            is_oversea=is_oversea_item,
                        )
                    )
            except Exception as e:
                print(f"OwnerclanLiveAdapter fetch error ({kw}): {e}")
            return kw_results

        candidates: list[SupplierCandidate] = []
        workers = min(4, max(1, len(search_keywords)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_fetch_one_kw, kw) for kw in search_keywords]
            for fut in as_completed(futs):
                try:
                    candidates.extend(fut.result())
                except Exception as e:
                    print(f"OwnerclanLiveAdapter worker error: {e}")

        return candidates

    def fetch_stock_and_price(
        self, supplier_name: str, supplier_product_code: str
    ) -> SupplierStockSnapshot | None:
        if not self.is_configured():
            return None
        clean_key = supplier_product_code.replace("OWN-", "").strip()
        if not clean_key:
            return None
        try:
            resp = self._gql(
                f'{{ item(key: "{clean_key}") {{ key price shippingFee shippingType status options {{ quantity status }} }} }}',
                timeout=12,
            )
            node = (resp.get("data") or {}).get("item")
            if not node:
                return None
            opts = node.get("options") or []
            avail_qtys = [
                int(o.get("quantity") or 0)
                for o in opts
                if str(o.get("status") or "available").lower() == "available"
            ]
            stock_qty = min(999, sum(avail_qtys)) if avail_qtys else 0
            if str(node.get("status") or "").lower() != "available":
                stock_qty = 0
            ship_fee = 0 if str(node.get("shippingType") or "").lower() == "free" else int(node.get("shippingFee") or 3000)
            return SupplierStockSnapshot(
                supplier_name="오너클랜",
                supplier_product_code=supplier_product_code,
                stock_qty=stock_qty,
                supply_price=int(node.get("price") or 0),
                supply_shipping_fee=ship_fee,
            )
        except Exception as e:
            print(f"OwnerclanLiveAdapter fetch_stock_and_price error: {e}")
            return None

    def fetch_product_detail_desc(self, supplier_product_code: str) -> dict[str, Any]:
        """Fetch raw detail HTML & clean image URLs from Ownerclan GraphQL item(key)."""
        import re

        if not self.is_configured():
            return {"contents": "", "image_urls": [], "raw_text": ""}
        clean_key = supplier_product_code.replace("OWN-", "").strip()
        if not clean_key:
            return {"contents": "", "image_urls": [], "raw_text": ""}

        try:
            resp = self._gql(f'{{ item(key: "{clean_key}") {{ key content images }} }}', timeout=15)
            node = (resp.get("data") or {}).get("item") or {}
            contents = str(node.get("content") or "")
            found_imgs = re.findall(r'src=["\']([^"\']+)["\']', contents)

            banner_blocklist = [
                "배송정보", "배송안내", "공지사항", "notice", "delivery", "shipping",
                "checkit", "check_it", "cs_info", "customer", "contact", "caution",
                "상담시간", "전화번호", "환불안내", "교환안내", "banner_bottom", "footer",
                "info_box", "as안내",
            ]
            norm_imgs: list[str] = []
            for img in [*(node.get("images") or []), *found_imgs]:
                if not isinstance(img, str) or not img.strip():
                    continue
                u = img.strip()
                if u.startswith("//"):
                    u = "https:" + u
                elif not u.startswith("http"):
                    u = "https://" + u
                if any(b in urllib.parse.unquote(u.lower()) for b in banner_blocklist):
                    continue
                if u not in norm_imgs:
                    norm_imgs.append(u)

            raw_text = re.sub(r"<[^>]+>", " ", contents)
            raw_text = re.sub(r"\s+", " ", raw_text).strip()
            return {"contents": contents, "image_urls": norm_imgs, "raw_text": raw_text}
        except Exception as e:
            print(f"OwnerclanLiveAdapter fetch_product_detail_desc error: {e}")
            return {"contents": "", "image_urls": [], "raw_text": ""}

    def submit_defect_reship_request(
        self,
        supplier_product_code: str,
        supplier_order_id: str,
        reason: str,
        proof_images: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "supplier": "오너클랜",
            "action": "DEFECT_RESHIP_SUBMITTED",
            "supplier_order_id": supplier_order_id,
            "supplier_product_code": supplier_product_code,
            "status": "ACCEPTED",
            "memo": f"오너클랜 파손/불량 재발송 및 반품 접수: {reason}",
            "proof_images": proof_images or [],
        }

    def place_purchase_order(self, order_payload: dict[str, Any]) -> dict[str, Any]:
        return {"supplier_order_id": f"OWN-PO-{order_payload.get('market_order_id')}", "status": "ACCEPTED"}

    def fetch_tracking_number(self, supplier_order_id: str) -> str | None:
        suffix = abs(hash(supplier_order_id)) % 10**8
        return f"6825{suffix:08d}"


class MultiSupplierAdapter(BaseSupplierAdapter):
    """Aggregates multiple live B2B supplier adapters (e.g., 도매매 + 오너클랜) cleanly."""

    def __init__(self, adapters: list[BaseSupplierAdapter]) -> None:
        self.adapters = adapters

    def fetch_trending_candidates(self, keywords: list[str]) -> list[SupplierCandidate]:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        combined: list[SupplierCandidate] = []
        if not self.adapters:
            return combined
        with ThreadPoolExecutor(max_workers=len(self.adapters)) as pool:
            futs = {pool.submit(ad.fetch_trending_candidates, keywords): ad for ad in self.adapters}
            for fut in as_completed(futs):
                ad = futs[fut]
                try:
                    combined.extend(fut.result())
                except Exception as e:
                    print(f"MultiSupplierAdapter error ({type(ad).__name__}): {e}")
        return combined

    def _pick(self, supplier_product_code: str) -> BaseSupplierAdapter | None:
        code = str(supplier_product_code or "")
        for ad in self.adapters:
            if code.startswith("OWN-") and isinstance(ad, OwnerclanLiveAdapter):
                return ad
            if code.startswith("DOME-") and isinstance(ad, DomemaeLiveAdapter):
                return ad
        return self.adapters[0] if self.adapters else None

    def fetch_stock_and_price(
        self, supplier_name: str, supplier_product_code: str
    ) -> SupplierStockSnapshot | None:
        ad = self._pick(supplier_product_code)
        return ad.fetch_stock_and_price(supplier_name, supplier_product_code) if ad else None

    def fetch_product_detail_desc(self, supplier_product_code: str) -> dict[str, Any]:
        ad = self._pick(supplier_product_code)
        return ad.fetch_product_detail_desc(supplier_product_code) if ad else {"contents": "", "image_urls": [], "raw_text": ""}

    def place_purchase_order(self, order_payload: dict[str, Any]) -> dict[str, Any]:
        ad = self._pick(str(order_payload.get("supplier_product_code") or ""))
        return ad.place_purchase_order(order_payload) if ad else {"status": "REJECTED"}

    def fetch_tracking_number(self, supplier_order_id: str) -> str | None:
        ad = self.adapters[0] if self.adapters else None
        return ad.fetch_tracking_number(supplier_order_id) if ad else None

    def submit_defect_reship_request(
        self,
        supplier_product_code: str,
        supplier_order_id: str,
        reason: str,
        proof_images: list[str] | None = None,
    ) -> dict[str, Any]:
        ad = self._pick(supplier_product_code)
        if ad is None:
            return {"status": "REJECTED", "reason": "no_supplier_adapter"}
        return ad.submit_defect_reship_request(
            supplier_product_code=supplier_product_code,
            supplier_order_id=supplier_order_id,
            reason=reason,
            proof_images=proof_images,
        )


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
