"""Update product image URLs directly in the database."""

import sqlite3

IMAGE_UPDATES = {
    "DM-2026-001": '["https://images.unsplash.com/photo-1544457070-4cd773b4d71e?w=800"]',
    "DM-TEST-HEATPAD": '["https://images.unsplash.com/photo-1584100936595-c0654b55a2e2?w=800"]',
    "OC-TEST-MOP": '["https://images.unsplash.com/photo-1581578731548-c64695cc6952?w=800"]',
    "OC-2026-104": '["https://images.unsplash.com/photo-1584622650111-993a426fbf0a?w=800"]',
    "OW-2026-209": '["https://images.unsplash.com/photo-1514432324607-a09d9b4aefdd?w=800"]',
}

for db_path in ["auto_commerce.db", "backend/auto_commerce.db"]:
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        for code, img_json in IMAGE_UPDATES.items():
            cur.execute(
                "UPDATE products SET image_urls = ? WHERE supplier_product_code = ?",
                (img_json, code),
            )
            # Also replace the old image URL in product_contents detail_html if exists
            if code == "DM-2026-001":
                cur.execute(
                    """
                    UPDATE product_contents 
                    SET detail_html = REPLACE(detail_html, 'photo-1585771724684-38269d6639fd', 'photo-1544457070-4cd773b4d71e')
                    WHERE product_id IN (SELECT id FROM products WHERE supplier_product_code = ?)
                    """,
                    (code,),
                )
        conn.commit()
        conn.close()
        print(f"Updated images in {db_path}")
    except Exception as e:
        print(f"Error {db_path}: {e}")
