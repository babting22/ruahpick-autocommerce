import sqlite3

# 로컬 프론트엔드 자체 서빙 경로 (/products/*.svg)
ASSET_MAP = {
    "DM-2026-001": "/products/humidifier.svg",
    "DM-TEST-HEATPAD": "/products/heatmat.svg",
    "OC-TEST-MOP": "/products/flatmop.svg",
}

for p in ["auto_commerce.db", "backend/auto_commerce.db"]:
    conn = sqlite3.connect(p)
    cur = conn.cursor()
    for code, url in ASSET_MAP.items():
        cur.execute(
            "UPDATE products SET image_urls = ? WHERE supplier_product_code = ?",
            ('["' + url + '"]', code),
        )
        cur.execute(
            """
            UPDATE product_contents
            SET detail_html = (
                SELECT REPLACE(
                    REPLACE(
                        REPLACE(detail_html, 'https://images.unsplash.com/photo-1608248597359-001099f7d2cf?w=800', ?),
                        'https://images.unsplash.com/photo-1544457070-4cd773b4d71e?w=800', ?
                    ),
                    'https://images.unsplash.com/photo-1585771724684-38269d6639fd?w=800', ?
                )
            )
            WHERE product_id IN (SELECT id FROM products WHERE supplier_product_code = ?)
            """,
            (url, url, url, code),
        )
    conn.commit()
    conn.close()
    print("Direct local SVG assets linked in", p)
