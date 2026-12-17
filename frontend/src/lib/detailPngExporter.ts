import { BuilderState, ProductItem } from "./api";

const DETAIL_WIDTH = 860;
const PAD_X = 40;
const INNER_W = DETAIL_WIDTH - PAD_X * 2;

function loadImageSafe(src: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    if (!src) return resolve(null);
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      try {
        const tc = document.createElement("canvas");
        tc.width = 2;
        tc.height = 2;
        const tctx = tc.getContext("2d");
        tctx?.drawImage(img, 0, 0, 2, 2);
        tctx?.getImageData(0, 0, 1, 1);
        resolve(img);
      } catch {
        resolve(null);
      }
    };
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

function wrapLines(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxW: number
): string[] {
  const paragraphs = String(text || "")
    .replace(/\r\n/g, "\n")
    .split("\n");
  const lines: string[] = [];

  for (const para of paragraphs) {
    const words = para.trim().split(/\s+/).filter(Boolean);
    if (!words.length) continue;
    let cur = "";
    for (const word of words) {
      const cand = cur ? `${cur} ${word}` : word;
      if (ctx.measureText(cand).width <= maxW) {
        cur = cand;
      } else {
        if (cur) lines.push(cur);
        if (ctx.measureText(word).width > maxW) {
          let chunk = "";
          for (const ch of Array.from(word)) {
            if (ctx.measureText(chunk + ch).width > maxW && chunk) {
              lines.push(chunk);
              chunk = ch;
            } else {
              chunk += ch;
            }
          }
          cur = chunk;
        } else {
          cur = word;
        }
      }
    }
    if (cur) lines.push(cur);
  }
  return lines.length ? lines : [""];
}

function drawRoundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
) {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.lineTo(x + w - rad, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
  ctx.lineTo(x + w, y + h - rad);
  ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
  ctx.lineTo(x + rad, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
  ctx.lineTo(x, y + rad);
  ctx.quadraticCurveTo(x, y, x + rad, y);
  ctx.closePath();
}

function drawCoverImage(
  ctx: CanvasRenderingContext2D,
  img: HTMLImageElement,
  x: number,
  y: number,
  w: number,
  h: number,
  radius = 14
) {
  ctx.save();
  drawRoundRect(ctx, x, y, w, h, radius);
  ctx.clip();
  const scale = Math.max(w / img.naturalWidth, h / img.naturalHeight);
  const dw = img.naturalWidth * scale;
  const dh = img.naturalHeight * scale;
  ctx.drawImage(img, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh);
  ctx.restore();
}

function getRatioHeight(ratio?: string): number {
  switch (ratio) {
    case "3:2":
      return Math.round((INNER_W * 2) / 3);
    case "16:9":
      return Math.round((INNER_W * 9) / 16);
    case "1:1":
      return INNER_W;
    case "3:4":
      return Math.round((INNER_W * 4) / 3);
    default:
      return Math.round((INNER_W * 3) / 4);
  }
}

export async function downloadDetailPagePng(
  product: ProductItem,
  builderState: BuilderState
): Promise<void> {
  const order = builderState.sectionOrder || Object.keys(builderState.sections || {});
  const sections = builderState.sections || {};

  // Preload all local/CORS-safe section images
  const loadedImages: Record<string, HTMLImageElement | null> = {};
  for (const key of order) {
    const sec = sections[key];
    if (!sec || !sec.enabled || sec.imageMode === "none") continue;
    const url =
      sec.generatedImage ||
      (key === "hero" ? builderState.cutout_image || builderState.hero_source_image : "");
    if (url) {
      loadedImages[key] = await loadImageSafe(url);
    }
  }

  // Two-pass layout: pass 1 measures height, pass 2 draws
  const measureCanvas = document.createElement("canvas");
  measureCanvas.width = DETAIL_WIDTH;
  measureCanvas.height = 100;
  const mctx = measureCanvas.getContext("2d")!;

  const renderPass = (ctx: CanvasRenderingContext2D, paint: boolean): number => {
    let y = 0;
    const bundleDiscount = Math.max(
      0,
      product.hook_option_price * 2 - product.main_option_price
    );

    for (const key of order) {
      const b = sections[key];
      if (!b || !b.enabled) continue;
      const img = loadedImages[key];
      const imgH = img ? getRatioHeight(b.aspectRatio) : 0;

      if (key === "hero") {
        const startY = y;
        let cy = y + 54;
        ctx.font = "700 14px Pretendard, 'Noto Sans KR', sans-serif";
        cy += 38;

        ctx.font = "800 32px Pretendard, 'Noto Sans KR', sans-serif";
        const titleLines = wrapLines(ctx, b.title || builderState.seo_title, INNER_W - 40);
        const titleStart = cy;
        cy += titleLines.length * 44 + 14;

        ctx.font = "400 17px Pretendard, 'Noto Sans KR', sans-serif";
        const subLines = wrapLines(ctx, b.subtitle || "", INNER_W - 80);
        const subStart = cy;
        cy += subLines.length * 28 + 26;

        const imgTop = cy;
        if (img) cy += imgH + 36;
        else cy += 24;

        const heroEndY = cy;
        if (paint) {
          const grad = ctx.createLinearGradient(0, startY, DETAIL_WIDTH, heroEndY);
          grad.addColorStop(0, "#0f172a");
          grad.addColorStop(1, "#1e293b");
          ctx.fillStyle = grad;
          ctx.fillRect(0, startY, DETAIL_WIDTH, heroEndY - startY);

          // Eyebrow pill
          ctx.font = "700 13px Pretendard, 'Noto Sans KR', sans-serif";
          const ebText = String(b.eyebrow || "CURATED EDITION");
          const ebW = ctx.measureText(ebText).width + 32;
          drawRoundRect(ctx, (DETAIL_WIDTH - ebW) / 2, startY + 46, ebW, 30, 15);
          ctx.fillStyle = "rgba(255,255,255,0.14)";
          ctx.fill();
          ctx.fillStyle = "#e2e8f0";
          ctx.textAlign = "center";
          ctx.fillText(ebText, DETAIL_WIDTH / 2, startY + 66);

          ctx.font = "800 32px Pretendard, 'Noto Sans KR', sans-serif";
          ctx.fillStyle = "#ffffff";
          titleLines.forEach((line, idx) =>
            ctx.fillText(line, DETAIL_WIDTH / 2, titleStart + 28 + idx * 44)
          );

          ctx.font = "400 17px Pretendard, 'Noto Sans KR', sans-serif";
          ctx.fillStyle = "#cbd5e1";
          subLines.forEach((line, idx) =>
            ctx.fillText(line, DETAIL_WIDTH / 2, subStart + 18 + idx * 28)
          );

          if (img) {
            drawCoverImage(ctx, img, PAD_X, imgTop, INNER_W, imgH, 16);
          }
          ctx.textAlign = "left";
        }
        y = heroEndY;

        // MD Comment block
        if (b.mdComment) {
          const cStart = y;
          ctx.font = "500 19px Pretendard, 'Noto Sans KR', sans-serif";
          const cLines = wrapLines(ctx, b.mdComment, INNER_W - 80);
          const cH = 96 + cLines.length * 32 + 44;
          if (paint) {
            ctx.fillStyle = "#fafaf9";
            ctx.fillRect(0, cStart, DETAIL_WIDTH, cH);
            ctx.fillStyle = "#1c1917";
            ctx.textAlign = "center";
            ctx.font = "900 22px Pretendard, sans-serif";
            ctx.fillText("MD's COMMENT", DETAIL_WIDTH / 2, cStart + 58);
            ctx.font = "500 19px Pretendard, 'Noto Sans KR', sans-serif";
            ctx.fillStyle = "#292524";
            cLines.forEach((line, idx) =>
              ctx.fillText(line, DETAIL_WIDTH / 2, cStart + 102 + idx * 32)
            );
            ctx.textAlign = "left";
          }
          y += cH;
        }
      } else if (key === "problem") {
        const startY = y;
        let cy = y + 48;
        ctx.font = "800 24px Pretendard, 'Noto Sans KR', sans-serif";
        const tLines = wrapLines(ctx, b.title || "", INNER_W);
        cy += 24 + tLines.length * 34 + 20;

        const pains: string[] = b.pains || [];
        ctx.font = "500 16px Pretendard, 'Noto Sans KR', sans-serif";
        const painBoxes = pains.map((p) => {
          const pl = wrapLines(ctx, `• ${p}`, INNER_W - 40);
          const h = pl.length * 26 + 26;
          return { lines: pl, h };
        });
        painBoxes.forEach((pb) => (cy += pb.h + 10));

        ctx.font = "600 16px Pretendard, 'Noto Sans KR', sans-serif";
        const solLines = wrapLines(ctx, b.solution || "", INNER_W - 44);
        const solH = solLines.length * 26 + 34;
        const solTop = cy + 6;
        cy = solTop + solH + 22;

        const imgTop = cy;
        if (img) cy += imgH + 40;
        else cy += 28;

        if (paint) {
          ctx.fillStyle = "#ffffff";
          ctx.fillRect(0, startY, DETAIL_WIDTH, cy - startY);
          ctx.fillStyle = "#b45309";
          ctx.font = "800 13px Pretendard, sans-serif";
          ctx.fillText(String(b.eyebrow || "WHY THIS ITEM"), PAD_X, startY + 56);

          ctx.fillStyle = "#0f172a";
          ctx.font = "800 24px Pretendard, 'Noto Sans KR', sans-serif";
          tLines.forEach((l, i) => ctx.fillText(l, PAD_X, startY + 90 + i * 34));

          let py = startY + 90 + tLines.length * 34 + 12;
          ctx.font = "500 16px Pretendard, 'Noto Sans KR', sans-serif";
          for (const pb of painBoxes) {
            drawRoundRect(ctx, PAD_X, py, INNER_W, pb.h, 12);
            ctx.fillStyle = "#fffbeb";
            ctx.fill();
            ctx.fillStyle = "#1c1917";
            pb.lines.forEach((l, i) => ctx.fillText(l, PAD_X + 20, py + 28 + i * 26));
            py += pb.h + 10;
          }

          drawRoundRect(ctx, PAD_X, solTop, INNER_W, solH, 14);
          ctx.fillStyle = "#0f172a";
          ctx.fill();
          ctx.fillStyle = "#f8fafc";
          ctx.font = "600 16px Pretendard, 'Noto Sans KR', sans-serif";
          solLines.forEach((l, i) => ctx.fillText(l, PAD_X + 22, solTop + 30 + i * 26));

          if (img) drawCoverImage(ctx, img, PAD_X, imgTop, INNER_W, imgH, 16);
        }
        y = cy;
      } else if (key === "checkpoints") {
        const startY = y;
        const items: Array<{ title: string; desc: string }> = b.items || [];
        const cardW = (INNER_W - 24) / 3;
        const cardH = 165;
        let cy = y + 110 + cardH + 24;
        const imgTop = cy;
        if (img) cy += imgH + 40;
        else cy += 24;

        if (paint) {
          ctx.fillStyle = "#f8fafc";
          ctx.fillRect(0, startY, DETAIL_WIDTH, cy - startY);
          ctx.textAlign = "center";
          ctx.fillStyle = "#2563eb";
          ctx.font = "800 13px Pretendard, sans-serif";
          ctx.fillText(String(b.eyebrow || "CHECK POINT 3가지"), DETAIL_WIDTH / 2, startY + 52);
          ctx.fillStyle = "#0f172a";
          ctx.font = "800 24px Pretendard, 'Noto Sans KR', sans-serif";
          ctx.fillText("왜 이 제품을 선택해야 할까요?", DETAIL_WIDTH / 2, startY + 88);
          ctx.textAlign = "left";

          items.slice(0, 3).forEach((item, idx) => {
            const cx = PAD_X + idx * (cardW + 12);
            const cyCard = startY + 110;
            drawRoundRect(ctx, cx, cyCard, cardW, cardH, 14);
            ctx.fillStyle = "#ffffff";
            ctx.fill();
            ctx.strokeStyle = "#e2e8f0";
            ctx.stroke();

            ctx.fillStyle = "#2563eb";
            ctx.font = "800 12px Pretendard, sans-serif";
            ctx.fillText(`POINT 0${idx + 1}`, cx + 18, cyCard + 30);

            ctx.fillStyle = "#0f172a";
            ctx.font = "800 17px Pretendard, 'Noto Sans KR', sans-serif";
            const tl = wrapLines(ctx, item.title, cardW - 36);
            tl.slice(0, 2).forEach((l, i) => ctx.fillText(l, cx + 18, cyCard + 58 + i * 24));

            ctx.fillStyle = "#475569";
            ctx.font = "400 14px Pretendard, 'Noto Sans KR', sans-serif";
            const dl = wrapLines(ctx, item.desc, cardW - 36);
            dl.slice(0, 3).forEach((l, i) => ctx.fillText(l, cx + 18, cyCard + 106 + i * 21));
          });

          if (img) drawCoverImage(ctx, img, PAD_X, imgTop, INNER_W, imgH, 16);
        }
        y = cy;
      } else if (key === "quality" || key === "process" || key === "usage") {
        const startY = y;
        let cy = y + 48;
        ctx.font = "800 24px Pretendard, 'Noto Sans KR', sans-serif";
        const tLines = wrapLines(ctx, b.title || "", INNER_W);
        cy += 24 + tLines.length * 34 + 12;

        ctx.font = "400 16px Pretendard, 'Noto Sans KR', sans-serif";
        const bodyText =
          b.body ||
          (b.steps || []).map((s: any) => `${s.step} · ${s.title}: ${s.desc}`).join("\n") ||
          (b.tips || []).map((t: any, i: number) => `0${i + 1}. ${t.title} — ${t.desc}`).join("\n");
        const bLines = wrapLines(ctx, bodyText, INNER_W);
        const bodyTop = cy;
        cy += bLines.length * 26 + 22;

        const imgTop = cy;
        if (img) cy += imgH + 44;
        else cy += 28;

        if (paint) {
          ctx.fillStyle = key === "process" ? "#f8fafc" : "#ffffff";
          ctx.fillRect(0, startY, DETAIL_WIDTH, cy - startY);
          ctx.fillStyle = "#0f766e";
          ctx.font = "800 13px Pretendard, sans-serif";
          ctx.fillText(String(b.eyebrow || key.toUpperCase()), PAD_X, startY + 54);
          ctx.fillStyle = "#0f172a";
          ctx.font = "800 24px Pretendard, 'Noto Sans KR', sans-serif";
          tLines.forEach((l, i) => ctx.fillText(l, PAD_X, startY + 88 + i * 34));
          ctx.fillStyle = "#475569";
          ctx.font = "400 16px Pretendard, 'Noto Sans KR', sans-serif";
          bLines.forEach((l, i) => ctx.fillText(l, PAD_X, bodyTop + 18 + i * 26));
          if (img) drawCoverImage(ctx, img, PAD_X, imgTop, INNER_W, imgH, 16);
        }
        y = cy;
      } else if (key === "options_reviews") {
        const startY = y;
        const optH = 148;
        let cy = y + 108 + optH + 28;
        const imgTop = cy;
        if (img) cy += imgH + 40;
        else cy += 28;

        if (paint) {
          ctx.fillStyle = "#f8fafc";
          ctx.fillRect(0, startY, DETAIL_WIDTH, cy - startY);
          ctx.textAlign = "center";
          ctx.fillStyle = "#b45309";
          ctx.font = "800 13px Pretendard, sans-serif";
          ctx.fillText("OPTIONS & REAL REVIEWS", DETAIL_WIDTH / 2, startY + 52);
          ctx.fillStyle = "#0f172a";
          ctx.font = "800 24px Pretendard, 'Noto Sans KR', sans-serif";
          ctx.fillText(String(b.title || "옵션 구성 비교"), DETAIL_WIDTH / 2, startY + 88);
          ctx.textAlign = "left";

          const halfW = (INNER_W - 16) / 2;
          const oy = startY + 108;

          // Option 1
          drawRoundRect(ctx, PAD_X, oy, halfW, optH, 14);
          ctx.fillStyle = "#ffffff";
          ctx.fill();
          ctx.strokeStyle = "#cbd5e1";
          ctx.stroke();
          ctx.fillStyle = "#334155";
          ctx.font = "700 13px Pretendard, sans-serif";
          ctx.fillText("옵션 01 · 단품 체험 (무료배송)", PAD_X + 20, oy + 34);
          ctx.fillStyle = "#0f172a";
          ctx.font = "900 26px Pretendard, sans-serif";
          ctx.fillText(`${product.hook_option_price.toLocaleString("ko-KR")}원`, PAD_X + 20, oy + 76);
          ctx.fillStyle = "#475569";
          ctx.font = "400 14px Pretendard, sans-serif";
          ctx.fillText("단품 1개 · 전 상품 100% 무료배송", PAD_X + 20, oy + 114);

          // Option 2 (1+1)
          const ox2 = PAD_X + halfW + 16;
          drawRoundRect(ctx, ox2, oy, halfW, optH, 14);
          ctx.fillStyle = "#eff6ff";
          ctx.fill();
          ctx.strokeStyle = "#2563eb";
          ctx.lineWidth = 2;
          ctx.stroke();
          ctx.lineWidth = 1;
          ctx.fillStyle = "#2563eb";
          ctx.font = "800 13px Pretendard, sans-serif";
          ctx.fillText("옵션 02 · BEST 1+1 합배송 특가", ox2 + 20, oy + 34);
          ctx.fillStyle = "#0f172a";
          ctx.font = "900 26px Pretendard, sans-serif";
          ctx.fillText(`${product.main_option_price.toLocaleString("ko-KR")}원`, ox2 + 20, oy + 76);
          ctx.fillStyle = "#1d4ed8";
          ctx.font = "600 14px Pretendard, sans-serif";
          ctx.fillText(`합배송 ${bundleDiscount.toLocaleString("ko-KR")}원 즉시 할인 적용`, ox2 + 20, oy + 114);

          if (img) drawCoverImage(ctx, img, PAD_X, imgTop, INNER_W, imgH, 16);
        }
        y = cy;
      } else if (key === "delivery") {
        const startY = y;
        const rows: Array<{ label: string; value: string }> = (b.rows || []).filter(
          (r: any) => !/도매매|공급사id|원문링크/i.test(`${r.label}${r.value}`)
        );
        let cy = y + 106;
        ctx.font = "400 14px Pretendard, 'Noto Sans KR', sans-serif";
        const rowLayouts = rows.map((r) => {
          const vl = wrapLines(ctx, r.value, INNER_W - 210);
          const h = Math.max(46, vl.length * 22 + 24);
          return { label: r.label, lines: vl, h };
        });
        rowLayouts.forEach((rl) => (cy += rl.h));
        cy += 48;

        if (paint) {
          ctx.fillStyle = "#ffffff";
          ctx.fillRect(0, startY, DETAIL_WIDTH, cy - startY);
          ctx.fillStyle = "#2563eb";
          ctx.font = "800 13px Pretendard, sans-serif";
          ctx.fillText("SPEC & DELIVERY GUIDE", PAD_X, startY + 52);
          ctx.fillStyle = "#0f172a";
          ctx.font = "800 22px Pretendard, 'Noto Sans KR', sans-serif";
          ctx.fillText(String(b.title || "상품 규격 및 배송 안내"), PAD_X, startY + 84);

          let ry = startY + 106;
          for (const rl of rowLayouts) {
            ctx.fillStyle = "#f8fafc";
            ctx.fillRect(PAD_X, ry, 180, rl.h);
            ctx.fillStyle = "#ffffff";
            ctx.fillRect(PAD_X + 180, ry, INNER_W - 180, rl.h);
            ctx.strokeStyle = "#e2e8f0";
            ctx.strokeRect(PAD_X, ry, INNER_W, rl.h);

            ctx.fillStyle = "#334155";
            ctx.font = "700 14px Pretendard, 'Noto Sans KR', sans-serif";
            ctx.fillText(rl.label, PAD_X + 16, ry + 28);

            ctx.fillStyle = "#1e293b";
            ctx.font = "400 14px Pretendard, 'Noto Sans KR', sans-serif";
            rl.lines.forEach((l, i) => ctx.fillText(l, PAD_X + 196, ry + 26 + i * 22));
            ry += rl.h;
          }
        }
        y = cy;
      }
    }

    return Math.max(600, y);
  };

  const totalH = renderPass(mctx, false);
  const outCanvas = document.createElement("canvas");
  outCanvas.width = DETAIL_WIDTH;
  outCanvas.height = Math.min(totalH, 16000);
  const octx = outCanvas.getContext("2d")!;
  octx.fillStyle = "#ffffff";
  octx.fillRect(0, 0, outCanvas.width, outCanvas.height);
  renderPass(octx, true);

  const safeTitle = (builderState.seo_title || product.product_name || "detail_page")
    .replace(/[\\/:*?"<>|]/g, "")
    .slice(0, 36);
  const link = document.createElement("a");
  link.download = `${safeTitle}_860px.png`;
  link.href = outCanvas.toDataURL("image/png");
  link.click();
}
