"""Update mock product images with high-accuracy matching Unsplash product photos."""

from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import SessionLocal, init_db
from app.db.models import Product, ProductContent
from app.engines.content_generator import generate_and_save_content

# Accurate product images from Unsplash
ACCURATE_IMAGES = {
    # 초음파 무선 가습기 -> 실제 미니/원목 무드등 가습기 사진
    "DM-2026-001": [
        "https://images.unsplash.com/photo-1544457070-4cd773b4d71e?w=800",
        "https://images.unsplash.com/photo-1585771724684-38269d6639fd?w=800",
    ],
    # 온열 탄소 매트 -> 침대 침구/온열 담요 매트 사진
    "DM-TEST-HEATPAD": [
        "https://images.unsplash.com/photo-1584100936595-c0654b55a2e2?w=800",
    ],
    # 물걸레 밀대 청소기 -> 깨끗한 마룻바닥 청소/밀대 걸레 사진
    "OC-TEST-MOP": [
        "https://images.unsplash.com/photo-1581578731548-c64695cc6952?w=800",
    ],
    # 규조토 발매트 -> 깔끔한 욕실 타일/매트 사진
    "OC-2026-104": [
        "https://images.unsplash.com/photo-1584622650111-993a426fbf0a?w=800",
    ],
    # 스테인리스 텀블러 -> 대용량 보온보냉 텀블러 사진
    "OW-2026-209": [
        "https://images.unsplash.com/photo-1514432324607-a09d9b4aefdd?w=800",
    ],
}


def update_images():
    init_db()
    db = SessionLocal()
    try:
        for code, urls in ACCURATE_IMAGES.items():
            p = db.query(Product).filter(Product.supplier_product_code == code).first()
            if p:
                p.image_urls = urls
                # Regenerate content HTML to reflect the new image immediately
                generate_and_save_content(db, p, dispatch_webhook=False)
                print(f"이미지 업데이트 완료: [{p.supplier_name}] {p.product_name}")
        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    update_images()
