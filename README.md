# Auto-Commerce Studio (위탁운영자동화)

국내 위탁판매(도매매 등) **블루오션 자동 소싱 · 8섹션 AI 상세페이지/860px 통이미지 생성 · 네이버 스마트스토어 자동 등록 · 주문/재고/CS 자동화** 풀스택 스튜디오입니다.

## 주요 기능
- **실시간 블루오션 소싱 엔진**: 매일 한국시간 자정(`00:00 KST`) 자동 실행 + 놓친 자정 자동 보정, 에누리 통합(스마트스토어·쿠팡·오픈마켓) 실시간 판매처 `10곳 미만` 검증, 시중 소매가 70% 초과 바가지 원가 차단, 순마진 `25% 이상` 검증
- **8섹션 상세페이지 스튜디오**: 860px 표준 8섹션 자동 구성, 섹션별 실사 생성·누끼 배경 합성, 860px PNG 저장, 사방넷·플렉스지 일괄 엑셀 내보내기
- **네이버 스마트스토어 원클릭 자동 등록/업데이트**: 네이버 커머스 API(bcrypt OAuth2) 연동, 헤드리스 Chrome 기반 860px 무이음 분할 통이미지 자동 렌더링 → 네이버 CDN 업로드 → 단품/1+1 옵션 조합 자동 등록

## 빠른 실행 (다른 PC에서 내려받아 실행할 때)

### 1. 환경변수 설정
```bash
cp .env.example .env
# .env 파일에 본인의 DOMAEMAE_API_KEY, NAVER_CLIENT_ID, NAVER_CLIENT_SECRET 등 입력
```
> **중요**: 새 PC나 클라우드 서버에서 네이버 스마트스토어 상품 등록을 실행하려면 [네이버 커머스 API 센터](https://apicenter.commerce.naver.com)의 **`API 호출 IP`** 목록에 해당 PC/서버의 공인 IP 주소를 추가해야 합니다.

### 2. 백엔드 실행 (FastAPI · 포트 8000)
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 3. 프론트엔드 실행 (Next.js · 포트 3000)
```powershell
cd frontend
npm install
npm run dev
```

브라우저에서 `http://localhost:3000` 접속

---

## 외부 접속 · 배포 방법 (2가지)

### 방법 1: 즉시 무료 HTTPS 외부 접속 (Cloudflare Tunnel · 네이버 커머스 IP 유지)
1. `frontend/.env.local`에 `DASHBOARD_PASSWORD=원하는비밀번호` 설정 (외부 도메인 접속 시 로그인 화면 자동 잠금)
2. 아래 명령어로 Cloudflare 터널 실행:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\start_external_tunnel.ps1
   ```
3. 출력되는 `https://xxxx.trycloudflare.com` 주소로 휴대폰·외부 PC 어디서나 접속

### 방법 2: 24시간 클라우드 배포 (Vercel + Docker / Render / 고정 IP VPS)
- **프론트엔드 (`frontend/`)**: Vercel에서 GitHub 저장소 Import → Root Directory를 `frontend`로 지정 → 환경변수 설정:
  - `BACKEND_INTERNAL_URL=https://배포된-백엔드-주소`
  - `DASHBOARD_PASSWORD=원하는비밀번호`
- **백엔드 (`backend/Dockerfile` 또는 `render.yaml` / `docker-compose.yml`)**:
  - Chromium + 한글 폰트(`fonts-noto-cjk`)가 내장된 `backend/Dockerfile`로 배포하면 860px 통이미지 스마트스토어 자동 등록이 그대로 동작합니다.
  - **중요**: 네이버 커머스 API를 클라우드에서 호출하려면 고정 공인 IP를 제공하는 VPS(AWS Lightsail / Oracle Cloud 등 + `docker-compose.yml`) 또는 Static Outbound IP 애드온을 사용하고, 해당 IP를 [네이버 커머스 API 센터](https://apicenter.commerce.naver.com) `API 호출 IP`에 추가하세요.

