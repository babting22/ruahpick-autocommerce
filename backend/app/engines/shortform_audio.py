"""Studio Audio & Mastering Engine for Drama Shortforms (shortform_audio.py).

Provides:
1. Multi-speaker Korean neural dialogue TTS via `edge-tts` (protagonist / friend / narrator).
2. Royalty-free warm K-drama Rhodes/felt-piano + ambient pad BGM synthesizer (numpy + wave).
3. Transparent Korean cinema subtitle & Ruah Pick CTA overlay plate generator (Pillow).
4. Ruah Pick branded Store Visit / Purchase CTA outro clip builder + FFmpeg 2-Act mastering
   (Act 1 8s + Act 2 8s + Ruah Pick CTA Outro 2.5s = ~18.5s H.264/AAC cinema MP4).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

KOREAN_VOICE_MAP: dict[str, str] = {
    "주인공": "ko-KR-SunHiNeural",
    "여자": "ko-KR-SunHiNeural",
    "친구": "ko-KR-InJoonNeural",
    "상대방": "ko-KR-InJoonNeural",
    "남자": "ko-KR-InJoonNeural",
    "나레이션": "ko-KR-SunHiNeural",
    "엔딩": "ko-KR-SunHiNeural",
}


def resolve_ffmpeg_binary() -> str | None:
    sys_bin = shutil.which("ffmpeg")
    if sys_bin:
        return sys_bin
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    return None


def load_korean_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\malgunbd.ttf",
            r"C:\Windows\Fonts\NanumGothicBold.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\malgun.ttf",
            r"C:\Windows\Fonts\NanumGothic.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        ]
    )
    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def generate_cinematic_bgm_wav(
    out_wav_path: Path,
    duration_seconds: float = 19.0,
    mood: str = "warm_drama",
    sample_rate: int = 44100,
) -> Path:
    """Synthesize a warm, mellow royalty-free K-drama electric-piano & pad BGM track."""
    total_samples = int(duration_seconds * sample_rate)
    t_full = np.arange(total_samples, dtype=np.float32) / sample_rate
    left = np.zeros(total_samples, dtype=np.float32)
    right = np.zeros(total_samples, dtype=np.float32)

    # Musical chord progressions (Hz) for warm Korean drama feel
    progressions: dict[str, list[list[float]]] = {
        # Cmaj9 -> Am9 -> Fmaj7 -> G6 (warm evening K-drama)
        "warm_drama": [
            [130.81, 261.63, 329.63, 392.00, 493.88, 587.33],
            [110.00, 220.00, 261.63, 329.63, 392.00, 493.88],
            [174.61, 261.63, 329.63, 440.00, 523.25],
            [196.00, 246.94, 329.63, 392.00, 440.00],
        ],
        # Dmaj7 -> Bm7 -> Gmaj7 -> A6 (cozy acoustic lo-fi)
        "cozy_lofi": [
            [146.83, 293.66, 369.99, 440.00, 554.37],
            [123.47, 246.94, 293.66, 369.99, 440.00],
            [196.00, 246.94, 293.66, 369.99, 493.88],
            [220.00, 277.18, 329.63, 369.99, 440.00],
        ],
        # Fmaj7 -> Em7 -> Dm7 -> Cmaj9 (bright daily lifestyle)
        "bright_daily": [
            [174.61, 261.63, 329.63, 440.00, 523.25],
            [164.81, 246.94, 293.66, 392.00, 493.88],
            [146.83, 261.63, 349.23, 440.00, 523.25],
            [130.81, 261.63, 329.63, 392.00, 587.33],
        ],
    }
    chords = progressions.get(mood, progressions["warm_drama"])
    bar_sec = 3.2
    num_bars = int(np.ceil(duration_seconds / bar_sec))

    for bar_idx in range(num_bars):
        chord = chords[bar_idx % len(chords)]
        bar_start = int(bar_idx * bar_sec * sample_rate)
        bar_len = min(int((bar_sec + 0.6) * sample_rate), total_samples - bar_start)
        if bar_len <= 0:
            break
        tb = np.arange(bar_len, dtype=np.float32) / sample_rate

        # Soft warm pad foundation
        pad_env = np.minimum(1.0, tb / 0.45) * np.exp(-tb * 0.42)
        pad_l = np.zeros(bar_len, dtype=np.float32)
        pad_r = np.zeros(bar_len, dtype=np.float32)
        for n_idx, freq in enumerate(chord[:4]):
            pad_l += 0.055 * np.sin(2 * np.pi * freq * tb) * pad_env
            pad_r += 0.055 * np.sin(2 * np.pi * (freq * 1.003) * tb + 0.4 * n_idx) * pad_env
        left[bar_start : bar_start + bar_len] += pad_l
        right[bar_start : bar_start + bar_len] += pad_r

        # Gentle Rhodes / felt-piano arpeggio notes
        for note_i, freq in enumerate(chord):
            offset_sec = note_i * 0.34
            n_start = bar_start + int(offset_sec * sample_rate)
            n_len = min(int(2.4 * sample_rate), total_samples - n_start)
            if n_len <= 0:
                break
            tn = np.arange(n_len, dtype=np.float32) / sample_rate
            attack = np.minimum(1.0, tn / 0.025)
            decay = np.exp(-tn * 1.55)
            # Warm Rhodes timbre (fundamental + gentle 2nd & 3rd harmonics)
            tone = (
                0.70 * np.sin(2 * np.pi * freq * tn)
                + 0.22 * np.sin(2 * np.pi * freq * 2.0 * tn) * np.exp(-tn * 2.5)
                + 0.08 * np.sin(2 * np.pi * freq * 3.0 * tn) * np.exp(-tn * 4.0)
            ) * attack * decay * 0.14
            pan = 0.38 + 0.24 * ((note_i % 3) / 2.0)
            left[n_start : n_start + n_len] += tone * (1.0 - pan)
            right[n_start : n_start + n_len] += tone * pan

    # Global smooth intro fade-in (1.0s) and outro fade-out (1.8s)
    fade_in = np.minimum(1.0, t_full / 1.0)
    fade_out = np.minimum(1.0, np.maximum(0.0, (duration_seconds - t_full) / 1.8))
    env = fade_in * fade_out
    left *= env
    right *= env

    # Soft limiter & normalize
    peak = float(max(np.max(np.abs(left)), np.max(np.abs(right)), 1e-5))
    scale = 0.65 / peak
    stereo = np.stack([left * scale, right * scale], axis=1)
    pcm = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)

    out_wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return out_wav_path


async def _edge_tts_save(text: str, voice: str, out_path: Path, rate: str = "+2%") -> None:
    import edge_tts

    comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await comm.save(str(out_path))


def _synthesize_line_sync(text: str, voice: str, out_path: Path, rate: str = "+2%") -> bool:
    clean = (text or "").strip().strip("“”\"'")
    if not clean:
        return False
    for attempt_voice in (voice, "ko-KR-SunHiNeural"):
        try:
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(_edge_tts_save(clean, attempt_voice, out_path, rate=rate))
            finally:
                loop.close()
            if out_path.exists() and out_path.stat().st_size > 500:
                return True
        except Exception:
            continue
    return False


def build_dialogue_audio_track(
    dialogue_lines: list[dict[str, Any]],
    total_duration: float,
    out_wav_path: Path,
) -> Path | None:
    """Synthesize timed multi-speaker Korean dialogue lines and mix onto a single timeline WAV."""
    ffmpeg_bin = resolve_ffmpeg_binary()
    if not ffmpeg_bin or not dialogue_lines:
        return None

    with tempfile.TemporaryDirectory(prefix="acs_tts_mix_") as tmp:
        tmp_dir = Path(tmp)
        clips: list[tuple[Path, int]] = []

        for idx, line in enumerate(dialogue_lines):
            text = str(line.get("text") or "").strip()
            if not text:
                continue
            speaker = str(line.get("speaker") or "주인공").strip()
            voice = KOREAN_VOICE_MAP.get(speaker, "ko-KR-SunHiNeural")
            start_sec = max(0.2, float(line.get("start_sec", idx * 3.4 + 0.6)))
            if start_sec >= total_duration - 0.5:
                continue
            mp3_file = tmp_dir / f"line_{idx:02d}.mp3"
            rate = "+5%" if speaker in ("엔딩", "나레이션") else "+2%"
            if _synthesize_line_sync(text, voice=voice, out_path=mp3_file, rate=rate):
                clips.append((mp3_file, int(start_sec * 1000)))

        if not clips:
            return None

        cmd = [ffmpeg_bin, "-y"]
        # Base silent track of exact total_duration
        cmd.extend(["-f", "lavfi", "-t", f"{total_duration:.2f}", "-i", "anullsrc=r=44100:cl=stereo"])
        for mp3_file, _ in clips:
            cmd.extend(["-i", str(mp3_file)])

        filter_parts: list[str] = []
        mix_inputs = ["[0:a]"]
        for i, (_, delay_ms) in enumerate(clips, start=1):
            filter_parts.append(
                f"[{i}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
                f"adelay={delay_ms}|{delay_ms},volume=1.35[d{i}]"
            )
            mix_inputs.append(f"[d{i}]")

        filter_parts.append(
            f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:normalize=0,"
            f"alimiter=limit=0.95[outa]"
        )
        cmd.extend(
            [
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                "[outa]",
                "-c:a",
                "pcm_s16le",
                str(out_wav_path),
            ]
        )
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode == 0 and out_wav_path.exists() and out_wav_path.stat().st_size > 1000:
            return out_wav_path
        return None


def _wrap_korean_text(text: str, font: Any, max_width: int, draw: ImageDraw.ImageDraw) -> list[str]:
    words = (text or "").strip().split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        test = f"{cur} {w}"
        bbox = draw.textbbox((0, 0), test, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            cur = test
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines[:2]


def render_subtitle_overlay_png(
    width: int,
    height: int,
    subtitle: str,
    speaker: str,
    drama_title: str,
    show_store_badge: bool,
    store_cta_badge: str,
    out_png_path: Path,
) -> Path:
    """Create a crisp transparent RGBA overlay plate for FFmpeg video compositing."""
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Top subtle cinema header badge
    f_badge = load_korean_font(max(16, int(width * 0.028)), bold=True)
    f_title = load_korean_font(max(16, int(width * 0.027)), bold=False)
    draw.rounded_rectangle([(24, 24), (186, 62)], radius=19, fill=(15, 23, 42, 185))
    draw.text((40, 32), "RUAH PICK", fill=(251, 191, 36, 255), font=f_badge)
    if drama_title:
        draw.text((198, 32), drama_title[:18], fill=(255, 255, 255, 235), font=f_title)

    # Subtle store-visit CTA pill in Act 2
    if show_store_badge and store_cta_badge:
        f_cta = load_korean_font(max(17, int(width * 0.030)), bold=True)
        bbox = draw.textbbox((0, 0), store_cta_badge, font=f_cta)
        cw = (bbox[2] - bbox[0]) + 42
        cx0 = (width - cw) // 2
        cy0 = height - int(height * 0.235)
        draw.rounded_rectangle(
            [(cx0, cy0), (cx0 + cw, cy0 + 48)],
            radius=24,
            fill=(245, 158, 11, 240),
        )
        draw.text((cx0 + 21, cy0 + 12), store_cta_badge, fill=(15, 23, 42, 255), font=f_cta)

    # Bottom gradient + crisp Korean drama subtitle
    clean_sub = (subtitle or "").strip()
    if clean_sub:
        sub_band_h = int(height * 0.20)
        for dy in range(sub_band_h):
            alpha = int(215 * ((dy / sub_band_h) ** 1.15))
            draw.line([(0, height - sub_band_h + dy), (width, height - sub_band_h + dy)], fill=(6, 10, 18, alpha))

        f_spk = load_korean_font(max(15, int(width * 0.026)), bold=True)
        f_sub = load_korean_font(max(24, int(width * 0.044)), bold=True)
        lines = _wrap_korean_text(clean_sub, f_sub, max_width=width - 64, draw=draw)
        if len(lines) == 1:
            bbox = draw.textbbox((0, 0), lines[0], font=f_sub)
            if (bbox[2] - bbox[0]) > width - 64:
                f_sub = load_korean_font(max(20, int(width * 0.036)), bold=True)
                lines = _wrap_korean_text(clean_sub, f_sub, max_width=width - 64, draw=draw)

        base_y = height - (124 if len(lines) == 2 else 96)
        if speaker and speaker not in ("", "자막"):
            sp_label = f"{speaker}"
            sb = draw.textbbox((0, 0), sp_label, font=f_spk)
            sw = (sb[2] - sb[0]) + 24
            sx = (width - sw) // 2
            sy = base_y - 38
            draw.rounded_rectangle([(sx, sy), (sx + sw, sy + 28)], radius=14, fill=(255, 255, 255, 45))
            draw.text((sx + 12, sy + 4), sp_label, fill=(253, 224, 71, 255), font=f_spk)

        for li, line_txt in enumerate(lines):
            lb = draw.textbbox((0, 0), line_txt, font=f_sub)
            tw = lb[2] - lb[0]
            tx = max(24, (width - tw) // 2)
            ty = base_y + li * int(f_sub.size * 1.32)
            draw.text((tx + 2, ty + 2), line_txt, fill=(0, 0, 0, 240), font=f_sub)
            draw.text((tx, ty), line_txt, fill=(255, 255, 255, 255), font=f_sub)

    overlay.save(out_png_path, format="PNG")
    return out_png_path


def render_ruahpick_cta_outro_image(
    bg_frame_path: Path,
    product_image_bytes: bytes | None,
    product_name: str,
    hook_price: int,
    main_price: int,
    store_cta_text: str,
    width: int,
    height: int,
    out_jpg_path: Path,
) -> Path:
    """Create a polished Ruah Pick branded store-visit & purchase CTA closing frame."""
    bg = ImageOps.fit(Image.open(bg_frame_path).convert("RGB"), (width, height), method=Image.Resampling.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=14))
    dark = Image.new("RGBA", (width, height), (8, 13, 26, 175))
    canvas = Image.alpha_composite(bg.convert("RGBA"), dark)
    draw = ImageDraw.Draw(canvas)

    # Center card
    card_w = int(width * 0.86)
    card_h = int(height * 0.62)
    cx0 = (width - card_w) // 2
    cy0 = (height - card_h) // 2
    draw.rounded_rectangle(
        [(cx0, cy0), (cx0 + card_w, cy0 + card_h)],
        radius=30,
        fill=(15, 23, 42, 232),
        outline=(251, 191, 36, 140),
        width=2,
    )

    f_brand = load_korean_font(max(18, int(width * 0.032)), bold=True)
    f_name = load_korean_font(max(24, int(width * 0.044)), bold=True)
    f_price = load_korean_font(max(28, int(width * 0.052)), bold=True)
    f_sub = load_korean_font(max(18, int(width * 0.030)), bold=False)
    f_btn = load_korean_font(max(22, int(width * 0.038)), bold=True)

    # Brand pill
    brand_txt = "RUAH PICK · 루아픽 공식 스마트스토어"
    bb = draw.textbbox((0, 0), brand_txt, font=f_brand)
    draw.text(((width - (bb[2] - bb[0])) // 2, cy0 + 34), brand_txt, fill=(251, 191, 36, 255), font=f_brand)

    # Actual product photo card inside outro
    cursor_y = cy0 + 84
    if product_image_bytes:
        try:
            import io

            pimg = ImageOps.fit(
                Image.open(io.BytesIO(product_image_bytes)).convert("RGB"),
                (int(card_w * 0.56), int(card_w * 0.56)),
                method=Image.Resampling.LANCZOS,
            )
            px0 = (width - pimg.width) // 2
            canvas.paste(pimg, (px0, cursor_y))
            draw = ImageDraw.Draw(canvas)
            draw.rectangle(
                [(px0, cursor_y), (px0 + pimg.width, cursor_y + pimg.height)],
                outline=(255, 255, 255, 160),
                width=3,
            )
            cursor_y += pimg.height + 28
        except Exception:
            cursor_y += 24

    # Product title (wrapped up to 2 lines)
    short_title = (product_name or "루아픽 추천 상품").strip()[:34]
    title_lines = _wrap_korean_text(short_title, f_name, card_w - 60, draw)
    for tl in title_lines:
        tb = draw.textbbox((0, 0), tl, font=f_name)
        draw.text(((width - (tb[2] - tb[0])) // 2, cursor_y), tl, fill=(255, 255, 255, 255), font=f_name)
        cursor_y += int(f_name.size * 1.35)

    cursor_y += 14
    price_txt = f"단품 {hook_price:,}원 · 무료배송"
    pb = draw.textbbox((0, 0), price_txt, font=f_price)
    draw.text(((width - (pb[2] - pb[0])) // 2, cursor_y), price_txt, fill=(52, 211, 153, 255), font=f_price)
    cursor_y += int(f_price.size * 1.45)

    if main_price and main_price > hook_price:
        bundle_txt = f"1+1 합배송 특가 {main_price:,}원"
        mb = draw.textbbox((0, 0), bundle_txt, font=f_sub)
        draw.text(((width - (mb[2] - mb[0])) // 2, cursor_y), bundle_txt, fill=(203, 213, 225, 255), font=f_sub)
        cursor_y += int(f_sub.size * 1.6)

    # CTA Button visual
    btn_txt = (store_cta_text or "루아픽 스토어에서 지금 확인하기 →").strip()[:26]
    btn_w = card_w - 72
    btn_h = 68
    bx0 = (width - btn_w) // 2
    by0 = min(cy0 + card_h - btn_h - 30, cursor_y + 16)
    draw.rounded_rectangle([(bx0, by0), (bx0 + btn_w, by0 + btn_h)], radius=34, fill=(3, 199, 90, 255))
    btb = draw.textbbox((0, 0), btn_txt, font=f_btn)
    draw.text(
        ((width - (btb[2] - btb[0])) // 2, by0 + (btn_h - (btb[3] - btb[1])) // 2 - 2),
        btn_txt,
        fill=(255, 255, 255, 255),
        font=f_btn,
    )

    canvas.convert("RGB").save(out_jpg_path, format="JPEG", quality=92)
    return out_jpg_path


def extract_last_frame_jpeg(mp4_path: Path, out_jpg_path: Path) -> Path:
    """Extract the exact final frame from Act 1 MP4 so Act 2 continues seamlessly."""
    ffmpeg_bin = resolve_ffmpeg_binary()
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg를 찾을 수 없습니다.")
    res = subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-sseof",
            "-0.15",
            "-i",
            str(mp4_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_jpg_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if res.returncode != 0 or not out_jpg_path.exists():
        raise RuntimeError(f"1막 마지막 프레임 추출 실패: {res.stderr[:180]}")
    return out_jpg_path


def master_drama_film(
    clip_paths: list[Path],
    out_mp4_path: Path,
    dialogue_lines: list[dict[str, Any]],
    subtitle_cues: list[dict[str, Any]],
    drama_title: str,
    product_name: str,
    hook_price: int,
    main_price: int,
    store_cta_text: str,
    bgm_mood: str = "warm_drama",
    product_image_bytes: bytes | None = None,
    aspect_ratio: str = "9:16",
    outro_seconds: float = 2.6,
    enable_dialogue_tts: bool = False,
    enable_subtitles: bool = False,
) -> tuple[Path, float]:
    """Concatenate multi-act live-action clips + clean Ruah Pick CTA outro with cinematic BGM.

    Clean cinema mode by default (enable_dialogue_tts=False, enable_subtitles=False):
    pure unobstructed live-action movie footage + natural ambience + warm K-drama piano BGM
    + minimal Ruah Pick store CTA closing card at the end.
    """
    ffmpeg_bin = resolve_ffmpeg_binary()
    if not ffmpeg_bin:
        raise RuntimeError("최종 영상 마스터링을 위한 ffmpeg를 찾을 수 없습니다.")

    if aspect_ratio == "16:9":
        vid_w, vid_h = 1280, 720
    elif aspect_ratio == "1:1":
        vid_w, vid_h = 720, 720
    else:
        vid_w, vid_h = 720, 1280

    with tempfile.TemporaryDirectory(prefix="acs_master_film_") as tmp:
        tmp_dir = Path(tmp)
        norm_clips: list[Path] = []

        # 1. Normalize each live-action clip to exact resolution, 24fps, 44.1kHz stereo audio
        for idx, cp in enumerate(clip_paths):
            norm_mp4 = tmp_dir / f"act_{idx + 1}.mp4"
            # Check if clip already has audio; if not, attach silent stereo audio so concat never fails
            res = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-i",
                    str(cp),
                    "-f",
                    "lavfi",
                    "-t",
                    "20",
                    "-i",
                    "anullsrc=r=44100:cl=stereo",
                    "-filter_complex",
                    (
                        f"[0:v]scale={vid_w}:{vid_h}:force_original_aspect_ratio=increase,"
                        f"crop={vid_w}:{vid_h},fps=24,format=yuv420p[v];"
                        f"[0:a?]volume=0.25[origa];[1:a]volume=0.0[sila]"
                    ),
                    "-map",
                    "[v]",
                    "-map",
                    "0:a?",
                    "-shortest",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "21",
                    "-c:a",
                    "aac",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(norm_mp4),
                ],
                capture_output=True,
                text=True,
                timeout=90,
            )
            if res.returncode != 0 or not norm_mp4.exists():
                # Retry cleanly without optional audio map when source clip has no audio stream
                res2 = subprocess.run(
                    [
                        ffmpeg_bin,
                        "-y",
                        "-i",
                        str(cp),
                        "-f",
                        "lavfi",
                        "-i",
                        "anullsrc=r=44100:cl=stereo",
                        "-vf",
                        f"scale={vid_w}:{vid_h}:force_original_aspect_ratio=increase,crop={vid_w}:{vid_h},fps=24,format=yuv420p",
                        "-map",
                        "0:v:0",
                        "-map",
                        "1:a:0",
                        "-shortest",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "21",
                        "-c:a",
                        "aac",
                        "-ar",
                        "44100",
                        "-ac",
                        "2",
                        str(norm_mp4),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
                if res2.returncode != 0 or not norm_mp4.exists():
                    raise RuntimeError(f"클립 정규화 실패: {res2.stderr[:200]}")
            norm_clips.append(norm_mp4)

        # 2. Build Ruah Pick Branded Store Visit / Purchase CTA Outro clip (2.6s)
        last_frame_jpg = extract_last_frame_jpeg(norm_clips[-1], tmp_dir / "last_frame.jpg")
        outro_jpg = render_ruahpick_cta_outro_image(
            bg_frame_path=last_frame_jpg,
            product_image_bytes=product_image_bytes,
            product_name=product_name,
            hook_price=hook_price,
            main_price=main_price,
            store_cta_text=store_cta_text,
            width=vid_w,
            height=vid_h,
            out_jpg_path=tmp_dir / "ruahpick_outro.jpg",
        )
        outro_mp4 = tmp_dir / "outro.mp4"
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-loop",
                "1",
                "-t",
                f"{outro_seconds:.2f}",
                "-i",
                str(outro_jpg),
                "-f",
                "lavfi",
                "-t",
                f"{outro_seconds:.2f}",
                "-i",
                "anullsrc=r=44100:cl=stereo",
                "-vf",
                f"fps=24,format=yuv420p,fade=t=in:st=0:d=0.35",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-shortest",
                str(outro_mp4),
            ],
            check=True,
            capture_output=True,
            timeout=45,
        )
        norm_clips.append(outro_mp4)

        # 3. Concatenate Act 1 + Act 2 + Ruah Pick CTA Outro into base_concat.mp4
        concat_list = tmp_dir / "concat.txt"
        concat_list.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in norm_clips),
            encoding="utf-8",
        )
        base_concat = tmp_dir / "base_concat.mp4"
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                str(base_concat),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )

        # Estimate total duration (~8s per live act + outro_seconds)
        live_acts_sec = 8.0 * len(clip_paths)
        total_duration = live_acts_sec + outro_seconds

        # 4. Generate warm K-drama BGM WAV (dialogue TTS strictly opt-in, off by default)
        bgm_wav = generate_cinematic_bgm_wav(
            tmp_dir / "bgm.wav",
            duration_seconds=total_duration + 0.5,
            mood=bgm_mood,
        )
        dialogue_wav = (
            build_dialogue_audio_track(
                dialogue_lines=dialogue_lines,
                total_duration=total_duration,
                out_wav_path=tmp_dir / "dialogue.wav",
            )
            if enable_dialogue_tts and dialogue_lines
            else None
        )

        # 5. Render subtitle overlay plates ONLY when explicitly enabled (off by default for pure cinema look)
        overlay_plates: list[tuple[Path, float, float]] = []
        if enable_subtitles and subtitle_cues:
            for idx, cue in enumerate(subtitle_cues):
                st = float(cue.get("start_sec", 0.0))
                et = float(cue.get("end_sec", st + 3.5))
                if st >= live_acts_sec:
                    continue
                et = min(et, live_acts_sec - 0.05)
                plate_png = render_subtitle_overlay_png(
                    width=vid_w,
                    height=vid_h,
                    subtitle=str(cue.get("subtitle") or ""),
                    speaker=str(cue.get("speaker") or ""),
                    drama_title=drama_title,
                    show_store_badge=(st >= live_acts_sec * 0.55),
                    store_cta_badge=f"루아픽 스토어 · {hook_price:,}원 무료배송",
                    out_png_path=tmp_dir / f"sub_{idx:02d}.png",
                )
                overlay_plates.append((plate_png, st, et))

        # 6. Final FFmpeg Master Pass: overlays + BGM + Korean dialogue + soft ambient audio
        cmd = [ffmpeg_bin, "-y", "-i", str(base_concat), "-i", str(bgm_wav)]
        dlg_input_idx: int | None = None
        if dialogue_wav and dialogue_wav.exists():
            dlg_input_idx = 2
            cmd.extend(["-i", str(dialogue_wav)])
            next_idx = 3
        else:
            next_idx = 2

        plate_indices: list[tuple[int, float, float]] = []
        for plate_path, st, et in overlay_plates:
            cmd.extend(["-i", str(plate_path)])
            plate_indices.append((next_idx, st, et))
            next_idx += 1

        filter_chains: list[str] = []
        cur_v = "[0:v]"
        for step_i, (p_idx, st, et) in enumerate(plate_indices):
            nxt_v = f"[v{step_i}]"
            filter_chains.append(
                f"{cur_v}[{p_idx}:v]overlay=0:0:enable='between(t,{st:.2f},{et:.2f})'{nxt_v}"
            )
            cur_v = nxt_v

        if cur_v == "[0:v]":
            filter_chains.append("[0:v]null[vout]")
            v_map = "[vout]"
        else:
            v_map = cur_v

        # Audio mix: clean cinema balance — natural live ambience + warm K-drama piano BGM
        if dlg_input_idx is not None:
            filter_chains.append("[0:a]volume=0.20[amb]")
            filter_chains.append("[1:a]volume=0.26[bgm]")
            filter_chains.append(f"[{dlg_input_idx}:a]volume=1.25[dlg]")
            filter_chains.append(
                "[amb][bgm][dlg]amix=inputs=3:duration=first:normalize=0,alimiter=limit=0.95[aout]"
            )
        else:
            filter_chains.append("[0:a]volume=0.45[amb]")
            filter_chains.append("[1:a]volume=0.58[bgm]")
            filter_chains.append(
                "[amb][bgm]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]"
            )

        out_mp4_path.parent.mkdir(parents=True, exist_ok=True)
        cmd.extend(
            [
                "-filter_complex",
                ";".join(filter_chains),
                "-map",
                v_map,
                "-map",
                "[aout]",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "21",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                "-shortest",
                str(out_mp4_path),
            ]
        )
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=150)
        if res.returncode != 0 or not out_mp4_path.exists():
            raise RuntimeError(f"최종 MP4 오디오·자막 마스터링 실패: {res.stderr[:280]}")

        return out_mp4_path, round(total_duration, 1)
