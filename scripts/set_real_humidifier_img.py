import sqlite3

# 확실한 실제 안개/수증기 분사 가습기 제품 사진 URL
HUMIDIFIER_IMG = "https://images.unsplash.com/photo-1608248597359-001099f7d2cf?w=800"

for p in ["auto_commerce.db", "backend/auto_commerce.db"]:
    conn = sqlite3.connect(p)
    cur = conn.cursor()
    cur.execute(
        "UPDATE products SET image_urls = ? WHERE supplier_product_code = ?",
        ('["' + HUMIDIFIER_IMG + '"]', "DM-2026-001"),
    )
    cur.execute(
        """
        UPDATE product_contents 
        SET detail_html = REPLACE(detail_html, 'photo-1544457070-4cd773b4d71e', 'photo-1608248597359-001099f7d2cf')
        WHERE product_id IN (SELECT id FROM products WHERE supplier_product_code = 'DM-2026-001')
        """
    )
    conn.commit()
    conn.close()
    print("Updated", p)
