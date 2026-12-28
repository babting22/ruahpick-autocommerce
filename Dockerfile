FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Seoul

# Install Chromium, ffmpeg, and Korean Noto CJK fonts for 860px slices & drama shortform encoding
RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium \
    ffmpeg \
    fonts-noto-cjk \
    fonts-nanum \
    libpq5 \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install backend Python dependencies
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# Copy backend source & static image directories + snapshot seed
COPY backend /app/backend
COPY frontend/public/products /app/frontend/public/products
COPY frontend/public/pages-media /app/frontend/public/generated
COPY frontend/public/snapshot.json /app/frontend/public/snapshot.json

RUN mkdir -p /app/frontend/public/generated

WORKDIR /app/backend

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
