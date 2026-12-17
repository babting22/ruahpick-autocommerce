-- Auto-Commerce Studio — PostgreSQL (Supabase) Schema
-- Includes PRD core tables (products, orders) + pipeline operational tables.

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 0. 소싱 원본 상품 테이블 (products_raw) - Module 1 출력
CREATE TABLE IF NOT EXISTS products_raw (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    supplier_name VARCHAR(50) NOT NULL,
    supplier_product_code VARCHAR(100) NOT NULL,
    raw_name VARCHAR(255) NOT NULL,
    category VARCHAR(100) NOT NULL,
    supply_price INT NOT NULL,
    supply_shipping_fee INT NOT NULL DEFAULT 3000,
    stock_qty INT NOT NULL DEFAULT 0,
    kc_cert_number VARCHAR(100),
    image_urls JSONB DEFAULT '[]'::jsonb,
    specs JSONB DEFAULT '{}'::jsonb,
    trend_keyword VARCHAR(100),
    filter_passed BOOLEAN NOT NULL DEFAULT FALSE,
    reject_reasons JSONB DEFAULT '[]'::jsonb,
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (supplier_name, supplier_product_code)
);

-- 1. 마스터 상품 테이블 (products) - PRD 4절 원형 스키마 유지
CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    supplier_name VARCHAR(50),            -- 공급처명 (도매매, 온채널, 오너클랜, 산지직송 등)
    supplier_product_code VARCHAR(100),   -- 공급처 상품코드
    product_name VARCHAR(255),            -- SEO 최적화 상품명
    category VARCHAR(100) DEFAULT '일반',  -- 상품 카테고리
    supply_price INT,                     -- 공급가 (VAT 포함)
    supply_shipping_fee INT,              -- 공급처 배송비
    hook_option_price INT,                -- 1번 미끼 옵션 판매가
    main_option_price INT,                -- 2번 주력 옵션 판매가 (1+1 합배송)
    expected_margin_rate FLOAT,           -- 예상 순마진율 (%)
    stock_qty INT,                        -- 실시간 재고 수량
    kc_cert_number VARCHAR(100),          -- KC 인증번호
    channel_prices JSONB DEFAULT '{}'::jsonb, -- 채널별(NAVER/COUPANG) 상세 가격/마진 스냅샷
    specs JSONB DEFAULT '{}'::jsonb,      -- 상세 스펙 메타데이터
    image_urls JSONB DEFAULT '[]'::jsonb, -- 대표/상세 이미지 URL 리스트
    status VARCHAR(20) DEFAULT 'PENDING', -- PENDING, ACTIVE, OUT_OF_STOCK, HALTED
    updated_at TIMESTAMP DEFAULT NOW()
);

-- 2. 주문 및 정산 원장 테이블 (orders) - PRD 4절 원형 스키마 유지
CREATE TABLE IF NOT EXISTS orders (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    market_name VARCHAR(30),              -- NAVER, COUPANG
    market_order_id VARCHAR(100) UNIQUE,
    product_id UUID REFERENCES products(id),
    option_type VARCHAR(20),              -- HOOK, MAIN
    qty INT,
    sale_amount INT,                      -- 실결제금액
    cost_amount INT,                      -- 매입원가 + 배송비
    market_fee INT,                       -- 마켓 수수료
    net_profit INT,                       -- 건당 실질 순수익
    tracking_number VARCHAR(100),         -- 송장번호
    customer_name VARCHAR(100),           -- 수취인명
    shipping_address TEXT,                -- 배송지
    order_status VARCHAR(30),             -- NEW, ORDERED, SHIPPED, DELIVERED, CLAIM
    settlement_expected_date DATE,        -- 정산 예정일
    created_at TIMESTAMP DEFAULT NOW()
);

-- 3. 생성 콘텐츠 저장 테이블 (product_contents) - Module 3
CREATE TABLE IF NOT EXISTS product_contents (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    product_id UUID UNIQUE REFERENCES products(id) ON DELETE CASCADE,
    detail_html TEXT NOT NULL,
    shortform_script JSONB NOT NULL,
    card_news JSONB NOT NULL,
    seo_title VARCHAR(255),
    webhook_sent_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- 4. 광고비 원장 테이블 (ad_spends) - Module 5
CREATE TABLE IF NOT EXISTS ad_spends (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    spend_date DATE NOT NULL,
    market_name VARCHAR(30) NOT NULL,     -- NAVER, COUPANG, META, YOUTUBE
    amount INT NOT NULL DEFAULT 0,
    memo VARCHAR(255),
    created_at TIMESTAMP DEFAULT NOW()
);

-- 5. 이상 감지 경고 로그 테이블 (alert_logs) - Module 4/5/6
CREATE TABLE IF NOT EXISTS alert_logs (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    alert_type VARCHAR(30) NOT NULL,      -- LOW_STOCK, REVERSE_MARGIN, PRICE_CHANGE, URGENT_CS
    severity VARCHAR(20) NOT NULL,        -- WARNING, CRITICAL
    product_id UUID REFERENCES products(id) ON DELETE SET NULL,
    title VARCHAR(255) NOT NULL,
    message TEXT NOT NULL,
    telegram_sent BOOLEAN DEFAULT FALSE,
    resolved BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT NOW()
);

-- 6. AI CS 응대 및 에스컬레이션 테이블 (cs_tickets) - Module 6
CREATE TABLE IF NOT EXISTS cs_tickets (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    market_name VARCHAR(30) NOT NULL,
    market_order_id VARCHAR(100),
    customer_message TEXT NOT NULL,
    has_attachment BOOLEAN DEFAULT FALSE,
    attachment_description TEXT,
    delay_days INT DEFAULT 0,
    category VARCHAR(40) NOT NULL,        -- SHIPPING_INQUIRY, EXCHANGE_RETURN, OPTION_CHANGE, URGENT_CLAIM, OTHER
    handling_mode VARCHAR(20) NOT NULL,   -- AUTO_REPLIED, ESCALATED
    auto_reply_text TEXT,
    escalation_reason TEXT,
    telegram_notified BOOLEAN DEFAULT FALSE,
    status VARCHAR(20) DEFAULT 'OPEN',    -- OPEN, RESOLVED, ESCALATED
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_products_status ON products(status);
CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at);
CREATE INDEX IF NOT EXISTS idx_orders_market_name ON orders(market_name);
CREATE INDEX IF NOT EXISTS idx_alert_logs_resolved ON alert_logs(resolved);
