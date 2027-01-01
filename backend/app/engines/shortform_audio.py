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
    seed_key: str = "",
) -> Path:
    """Synthesize a distinct, product-tailored royalty-free BGM track.

    Each mood has a genuinely different tempo, instrumentation timbre, chord voicing,
    and rhythmic/melodic contour, plus a deterministic per-product key & motif variation
    via `seed_key` so different products never share an identical looped track.
    """
    import hashlib

    total_samples = int(duration_seconds * sample_rate)
    t_full = np.arange(total_samples, dtype=np.float32) / sample_rate
    left = np.zeros(total_samples, dtype=np.float32)
    right = np.zeros(total_samples, dtype=np.float32)

    # Deterministic per-product transposition & motif selector so every product sounds unique
    h_int = int(hashlib.sha256((seed_key or mood).encode("utf-8")).hexdigest()[:8], 16)
    semitone_shifts = (-2, -1, 0, 2, 3, 5)
    semi = semitone_shifts[h_int % len(semitone_shifts)] if seed_key else 0
    pitch_mul = float(2.0 ** (semi / 12.0))
    motif_variant = (h_int >> 4) % 3

    style_specs: dict[str, dict[str, Any]] = {
        # Intimate slow K-drama felt-piano + warm cello/string pad
        "warm_drama": {
            "bar_sec": 3.2,
            "chords": [
                [130.81, 261.63, 329.63, 392.00, 493.88, 587.33],  # Cmaj9
                [110.00, 220.00, 261.63, 329.63, 392.00, 493.88],  # Am9
                [174.61, 261.63, 329.63, 440.00, 523.25],          # Fmaj7
                [196.00, 246.94, 329.63, 392.00, 440.00],          # G6
            ],
            "note_step": 0.36,
            "decay": 1.45,
            "timbre": "felt_piano",
            "pulse": False,
        },
        # Cafe desk / stationery lo-fi Rhodes + gentle acoustic pluck + soft swing pulse
        "cozy_lofi": {
            "bar_sec": 2.65,
            "chords": [
                [146.83, 293.66, 369.99, 440.00, 554.37, 659.25],  # Dmaj9
                [123.47, 246.94, 293.66, 369.99, 440.00, 554.37],  # Bm9
                [196.00, 246.94, 369.99, 440.00, 493.88, 587.33],  # Gmaj9
                [220.00, 277.18, 329.63, 440.00, 493.88],          # A9
            ],
            "note_step": 0.28,
            "decay": 2.10,
            "timbre": "cafe_guitar",
            "pulse": True,
        },
        # Upbeat lifestyle marimba/kalimba + airy bright pluck (laundry, outdoor, daily goods)
        "bright_daily": {
            "bar_sec": 2.20,
            "chords": [
                [174.61, 261.63, 329.63, 440.00, 523.25, 659.25],  # Fmaj9
                [196.00, 246.94, 293.66, 392.00, 493.88, 587.33],  # G6
                [164.81, 246.94, 329.63, 392.00, 493.88, 587.33],  # Em7
                [130.81, 261.63, 329.63, 392.00, 523.25, 659.25],  # Cmaj7
            ],
            "note_step": 0.22,
            "decay": 3.40,
            "timbre": "kalimba",
            "pulse": True,
        },
        # Airy serene harp / glass celesta shimmer + lush ambient pad (humidifier, sleep, spa)
        "serene_mist": {
            "bar_sec": 3.45,
            "chords": [
                [116.54, 233.08, 293.66, 349.23, 440.00, 587.33],  # Bbmaj9
                [146.83, 220.00, 261.63, 349.23, 440.00, 523.25],  # Dm7
                [155.56, 233.08, 293.66, 392.00, 466.16, 587.33],  # Ebmaj7
                [174.61, 233.08, 261.63, 349.23, 440.00, 523.25],  # F6sus
            ],
            "note_step": 0.40,
            "decay": 1.15,
            "timbre": "celesta_harp",
            "pulse": False,
        },
    }
    spec = style_specs.get(mood, style_specs["warm_drama"])
    chords = spec["chords"]
    bar_sec = float(spec["bar_sec"])
    note_step = float(spec["note_step"])
    decay_rate = float(spec["decay"])
    timbre = str(spec["timbre"])
    use_pulse = bool(spec["pulse"])
    num_bars = int(np.ceil(duration_seconds / bar_sec))

    for bar_idx in range(num_bars):
        chord = [f * pitch_mul for f in chords[bar_idx % len(chords)]]
        bar_start = int(bar_idx * bar_sec * sample_rate)
        bar_len = min(int((bar_sec + 0.6) * sample_rate), total_samples - bar_start)
        if bar_len <= 0:
            break
        tb = np.arange(bar_len, dtype=np.float32) / sample_rate

        # Warm ambient pad foundation tailored to mood
        pad_gain = 0.042 if timbre in ("kalimba", "cafe_guitar") else 0.058
        pad_env = np.minimum(1.0, tb / 0.42) * np.exp(-tb * (0.55 if use_pulse else 0.36))
        pad_l = np.zeros(bar_len, dtype=np.float32)
        pad_r = np.zeros(bar_len, dtype=np.float32)
        for n_idx, freq in enumerate(chord[:4]):
            detune = 1.004 if timbre == "celesta_harp" else 1.0025
            pad_l += pad_gain * np.sin(2 * np.pi * freq * tb) * pad_env
            pad_r += pad_gain * np.sin(2 * np.pi * (freq * detune) * tb + 0.5 * n_idx) * pad_env
        left[bar_start : bar_start + bar_len] += pad_l
        right[bar_start : bar_start + bar_len] += pad_r

        # Distinct arpeggio order per motif_variant so melody contour differs across products
        if motif_variant == 1:
            note_order = [0, 2, 4, 3, 5 % len(chord), 2]
        elif motif_variant == 2:
            note_order = [0, 4, 2, 5 % len(chord), 3, 1]
        else:
            note_order = list(range(len(chord)))

        for step_i, idx_in_chord in enumerate(note_order):
            freq = chord[idx_in_chord % len(chord)]
            # Add gentle octave shimmer on top note for celesta/kalimba
            if timbre in ("celesta_harp", "kalimba") and step_i in (2, 4):
                freq *= 2.0
            offset_sec = step_i * note_step
            if offset_sec >= bar_sec:
                break
            n_start = bar_start + int(offset_sec * sample_rate)
            n_len = min(int(2.2 * sample_rate), total_samples - n_start)
            if n_len <= 0:
                break
            tn = np.arange(n_len, dtype=np.float32) / sample_rate
            attack = np.minimum(1.0, tn / (0.008 if timbre in ("kalimba", "cafe_guitar") else 0.028))
            decay = np.exp(-tn * decay_rate)

            if timbre == "kalimba":
                tone = (
                    0.78 * np.sin(2 * np.pi * freq * tn)
                    + 0.16 * np.sin(2 * np.pi * freq * 2.98 * tn) * np.exp(-tn * 9.0)
                    + 0.06 * np.sin(2 * np.pi * freq * 5.4 * tn) * np.exp(-tn * 14.0)
                ) * attack * decay * 0.16
            elif timbre == "cafe_guitar":
                tone = (
                    0.62 * np.sin(2 * np.pi * freq * tn)
                    + 0.25 * np.sin(2 * np.pi * freq * 2.0 * tn) * np.exp(-tn * 3.2)
                    + 0.13 * np.sin(2 * np.pi * freq * 3.0 * tn) * np.exp(-tn * 5.0)
                ) * attack * decay * 0.15
            elif timbre == "celesta_harp":
                tone = (
                    0.65 * np.sin(2 * np.pi * freq * tn)
                    + 0.25 * np.sin(2 * np.pi * freq * 2.0 * tn) * np.exp(-tn * 1.8)
                    + 0.10 * np.sin(2 * np.pi * freq * 4.0 * tn) * np.exp(-tn * 3.2)
                ) * attack * decay * 0.13
            else:
                tone = (
                    0.72 * np.sin(2 * np.pi * freq * tn)
                    + 0.20 * np.sin(2 * np.pi * freq * 2.0 * tn) * np.exp(-tn * 2.6)
                    + 0.08 * np.sin(2 * np.pi * freq * 3.0 * tn) * np.exp(-tn * 4.2)
                ) * attack * decay * 0.14

            pan = 0.34 + 0.32 * ((step_i % 3) / 2.0)
            left[n_start : n_start + n_len] += tone * (1.0 - pan)
            right[n_start : n_start + n_len] += tone * pan

        # Soft brushed rim/kick groove for cafe lo-fi & bright daily styles
        if use_pulse:
            beat_sec = bar_sec / 4.0
            for b_i in range(4):
                b_start = bar_start + int(b_i * beat_sec * sample_rate)
                b_len = min(int(0.14 * sample_rate), total_samples - b_start)
                if b_len <= 0:
                    break
                tb_hit = np.arange(b_len, dtype=np.float32) / sample_rate
                if b_i in (0, 2):
                    # Soft muted warm thump
                    f_sweep = 95.0 * np.exp(-tb_hit * 26.0) + 46.0
                    hit = np.sin(2 * np.pi * f_sweep * tb_hit) * np.exp(-tb_hit * 22.0) * 0.075
                else:
                    # Gentle wooden finger-snap / rim click
                    hit = np.sin(2 * np.pi * 1450.0 * tb_hit) * np.exp(-tb_hit * 55.0) * 0.032
                left[b_start : b_start + b_len] += hit
                right[b_start : b_start + b_len] += hit

    # Global smooth intro fade-in (0.9s) and outro fade-out (1.8s)
    fade_in = np.minimum(1.0, t_full / 0.9)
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


def load_korean_serif_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load refined Korean editorial serif font (NanumMyeongjo / KoPubBatang / NotoSerif)."""
    candidates = (
        [
            r"C:\Windows\Fonts\NanumMyeongjoBold.ttf",
            r"C:\Windows\Fonts\KoPubBatangBold.ttf",
            "/usr/share/fonts/truetype/nanum/NanumMyeongjoBold.ttf",
            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\NanumMyeongjo.ttf",
            r"C:\Windows\Fonts\KoPubBatangMedium.ttf",
            r"C:\Windows\Fonts\KoPubBatangLight.ttf",
            r"C:\Windows\Fonts\NotoSerifKR-VF.ttf",
            "/usr/share/fonts/truetype/nanum/NanumMyeongjo.ttf",
            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        ]
    )
    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return load_korean_font(size, bold=bold)


def load_korean_light_sans(size: int, medium: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load sleek editorial Korean sans-serif (NotoSansKR / Malgun Semilight / NanumGothic)."""
    candidates = (
        [
            r"C:\Windows\Fonts\NotoSansKR-Medium.ttf",
            r"C:\Windows\Fonts\NanumGothic.ttf",
            r"C:\Windows\Fonts\malgun.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
            "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        ]
        if medium
        else [
            r"C:\Windows\Fonts\NotoSansKR-Regular.ttf",
            r"C:\Windows\Fonts\malgunsl.ttf",
            r"C:\Windows\Fonts\NanumGothicLight.ttf",
            r"C:\Windows\Fonts\malgun.ttf",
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
    return load_korean_font(size, bold=False)


def load_luxury_latin_serif(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fp in (
        r"C:\Windows\Fonts\georgia.ttf",
        r"C:\Windows\Fonts\cambria.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    ):
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return load_korean_serif_font(size, bold=False)


def clean_editorial_product_name(raw_name: str) -> str:
    """Strip noisy wholesale/SEO keyword repetition for refined luxury editorial display."""
    import re

    t = re.sub(r"\[[^\]]+\]", " ", raw_name or "")
    t = re.sub(r"\([^)]+\)", " ", t)
    tokens = [w.strip() for w in re.split(r"\s+", t) if w.strip()]
    # Deduplicate overlapping compound SEO suffixes (e.g., 무드등 / 센서야간등 / 충전식센서등 / 센서무드등)
    picked: list[str] = []
    seen_roots: set[str] = set()
    roots = ("무드등", "센서등", "야간등", "가습기", "다이어리", "건조대", "옷걸이", "넥워머", "텀블러", "멀티탭")
    for tok in tokens:
        matched_root = next((r for r in roots if r in tok), None)
        if matched_root:
            if matched_root in seen_roots:
                continue
            seen_roots.add(matched_root)
        elif tok in picked:
            continue
        picked.append(tok)
        if len(" ".join(picked)) >= 18 or len(picked) >= 4:
            break
    cleaned = " ".join(picked).strip()
    return cleaned[:24] if cleaned else (raw_name or "루아픽 셀렉션")[:22]


def _make_rounded_image(img: Image.Image, radius: int) -> Image.Image:
    rgba = img.convert("RGBA")
    mask = Image.new("L", rgba.size, 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle([(0, 0), (rgba.width - 1, rgba.height - 1)], radius=radius, fill=255)
    out = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    out.paste(rgba, (0, 0), mask)
    return out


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
    drama_title: str = "",
) -> Path:
    """Create a quiet-luxury editorial closing frame (Aesop / Tamburins / cinema lookbook aesthetic).

    No chunky navy card, no bright yellow border, no neon green button, no wholesale SEO spam.
    """
    import io

    bg = ImageOps.fit(
        Image.open(bg_frame_path).convert("RGB"),
        (width, height),
        method=Image.Resampling.LANCZOS,
    )
    bg = bg.filter(ImageFilter.GaussianBlur(radius=24))

    # Rich warm charcoal-espresso vertical cinema gradient overlay (full-bleed)
    grad = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    for y in range(height):
        t = y / max(1, height - 1)
        alpha = int(172 + 46 * (t ** 1.2))
        gdraw.line([(0, y), (width, y)], fill=(14, 12, 10, alpha))
    canvas = Image.alpha_composite(bg.convert("RGBA"), grad)
    draw = ImageDraw.Draw(canvas)

    champagne = (226, 206, 174, 255)
    champagne_soft = (226, 206, 174, 145)
    ivory = (250, 246, 238, 255)
    warm_muted = (206, 198, 187, 235)
    espresso = (24, 20, 17, 255)

    # Delicate 1px inset editorial hairline frame
    pad_x = int(width * 0.055)
    pad_y = int(height * 0.036)
    draw.rectangle(
        [(pad_x, pad_y), (width - pad_x, height - pad_y)],
        outline=(226, 206, 174, 72),
        width=1,
    )

    is_vertical = height >= width
    f_wordmark = load_luxury_latin_serif(max(20, int(width * 0.032)))
    f_kicker = load_luxury_latin_serif(max(11, int(width * 0.017)))
    f_editorial = load_korean_serif_font(max(26, int(width * 0.044)), bold=False)
    f_pname = load_korean_light_sans(max(18, int(width * 0.029)), medium=False)
    f_price = load_korean_light_sans(max(20, int(width * 0.031)), medium=True)
    f_bundle = load_korean_light_sans(max(15, int(width * 0.022)), medium=False)
    f_btn = load_korean_light_sans(max(19, int(width * 0.029)), medium=True)
    f_foot = load_luxury_latin_serif(max(11, int(width * 0.017)))

    # 1. Top luxury wordmark: R U A H   P I C K
    cursor_y = int(height * (0.095 if is_vertical else 0.08))
    wordmark = "R  U  A  H    P  I  C  K"
    wb = draw.textbbox((0, 0), wordmark, font=f_wordmark)
    draw.text(((width - (wb[2] - wb[0])) // 2, cursor_y), wordmark, fill=champagne, font=f_wordmark)
    cursor_y += (wb[3] - wb[1]) + 18

    # Hairline accent bar
    draw.line([(width // 2 - 22, cursor_y), (width // 2 + 22, cursor_y)], fill=champagne_soft, width=1)
    cursor_y += 14

    kicker = "CURATED  LIVING  OBJECT"
    kb = draw.textbbox((0, 0), kicker, font=f_kicker)
    draw.text(((width - (kb[2] - kb[0])) // 2, cursor_y), kicker, fill=champagne_soft, font=f_kicker)
    cursor_y += (kb[3] - kb[1]) + int(height * (0.045 if is_vertical else 0.035))

    # 2. Softly rounded clean editorial product visual (no harsh white frame, subtle shadow)
    if product_image_bytes:
        try:
            thumb_side = int(min(width * 0.54, height * (0.31 if is_vertical else 0.34)))
            pimg = ImageOps.fit(
                Image.open(io.BytesIO(product_image_bytes)).convert("RGB"),
                (thumb_side, thumb_side),
                method=Image.Resampling.LANCZOS,
            )
            rounded = _make_rounded_image(pimg, radius=22)
            px0 = (width - thumb_side) // 2

            # Soft dark elevation shadow behind product frame
            shadow = Image.new("RGBA", (thumb_side + 40, thumb_side + 40), (0, 0, 0, 0))
            sdraw = ImageDraw.Draw(shadow)
            sdraw.rounded_rectangle(
                [(20, 24), (thumb_side + 20, thumb_side + 24)],
                radius=24,
                fill=(0, 0, 0, 120),
            )
            shadow = shadow.filter(ImageFilter.GaussianBlur(radius=14))
            canvas.alpha_composite(shadow, (px0 - 20, cursor_y - 16))
            canvas.alpha_composite(rounded, (px0, cursor_y))
            draw = ImageDraw.Draw(canvas)
            # Subtle warm champagne 1px rim
            draw.rounded_rectangle(
                [(px0, cursor_y), (px0 + thumb_side - 1, cursor_y + thumb_side - 1)],
                radius=22,
                outline=(226, 206, 174, 85),
                width=1,
            )
            cursor_y += thumb_side + int(height * (0.042 if is_vertical else 0.03))
        except Exception:
            cursor_y += 24

    # 3. Poetic serif headline (drama_title)
    poetic_headline = (drama_title or "당신의 일상에 머무는 가장 따뜻한 빛").strip()[:28]
    head_lines = _wrap_korean_text(poetic_headline, f_editorial, int(width * 0.78), draw)
    for hl in head_lines:
        hb = draw.textbbox((0, 0), hl, font=f_editorial)
        draw.text(((width - (hb[2] - hb[0])) // 2, cursor_y), hl, fill=ivory, font=f_editorial)
        cursor_y += int(f_editorial.size * 1.48)

    cursor_y += 14
    draw.line([(width // 2 - 16, cursor_y), (width // 2 + 16, cursor_y)], fill=(226, 206, 174, 95), width=1)
    cursor_y += 22

    # 4. Refined short product name (no wholesale SEO keyword spam)
    clean_name = clean_editorial_product_name(product_name)
    nb = draw.textbbox((0, 0), clean_name, font=f_pname)
    draw.text(((width - (nb[2] - nb[0])) // 2, cursor_y), clean_name, fill=warm_muted, font=f_pname)
    cursor_y += int(f_pname.size * 1.75)

    # 5. Understated luxury price typography
    price_txt = f"{hook_price:,}원  ·  전 상품 무료배송"
    pb = draw.textbbox((0, 0), price_txt, font=f_price)
    draw.text(((width - (pb[2] - pb[0])) // 2, cursor_y), price_txt, fill=ivory, font=f_price)
    cursor_y += int(f_price.size * 1.55)

    if main_price and main_price > hook_price:
        bundle_txt = f"1+1 듀오 세트  {main_price:,}원"
        mb = draw.textbbox((0, 0), bundle_txt, font=f_bundle)
        draw.text(((width - (mb[2] - mb[0])) // 2, cursor_y), bundle_txt, fill=champagne_soft, font=f_bundle)
        cursor_y += int(f_bundle.size * 1.9)

    # 6. High-visibility quiet-luxury burnished amber-gold CTA pill (bold & prominent, never cheap neon)
    raw_cta = (store_cta_text or "루아픽 스토어에서 만나보기").replace("→", "").strip()
    if "확인하기" in raw_cta and raw_cta == "루아픽 스토어에서 지금 확인하기":
        raw_cta = "루아픽 스토어에서 만나보기"
    btn_txt = f"{raw_cta[:20]}  ›"
    f_btn_bold = load_korean_font(max(26, int(width * 0.039)), bold=True)
    btn_w = int(min(width * 0.76, 540))
    btn_h = 76 if is_vertical else 62
    bx0 = (width - btn_w) // 2
    by0 = min(height - pad_y - btn_h - 56, max(cursor_y + 18, int(height * 0.785)))

    # Soft warm amber glow behind CTA button for luxury prominence
    btn_glow = Image.new("RGBA", (btn_w + 48, btn_h + 48), (0, 0, 0, 0))
    bgdraw = ImageDraw.Draw(btn_glow)
    bgdraw.rounded_rectangle(
        [(24, 24), (btn_w + 24, btn_h + 24)],
        radius=btn_h // 2,
        fill=(217, 155, 67, 105),
    )
    btn_glow = btn_glow.filter(ImageFilter.GaussianBlur(radius=14))
    canvas.alpha_composite(btn_glow, (bx0 - 24, by0 - 24))

    # Burnished warm gold vertical gradient pill
    pill = Image.new("RGBA", (btn_w, btn_h), (0, 0, 0, 0))
    pdraw = ImageDraw.Draw(pill)
    for py in range(btn_h):
        frac = py / max(1, btn_h - 1)
        r_c = int(224 - 28 * frac)
        g_c = int(169 - 31 * frac)
        b_c = int(84 - 24 * frac)
        pdraw.line([(0, py), (btn_w, py)], fill=(r_c, g_c, b_c, 255))
    pill_rounded = _make_rounded_image(pill, radius=btn_h // 2)
    canvas.alpha_composite(pill_rounded, (bx0, by0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(
        [(bx0, by0), (bx0 + btn_w - 1, by0 + btn_h - 1)],
        radius=btn_h // 2,
        outline=(255, 232, 186, 170),
        width=1,
    )

    btb = draw.textbbox((0, 0), btn_txt, font=f_btn_bold)
    tx_btn = (width - (btb[2] - btb[0])) // 2
    ty_btn = by0 + (btn_h - (btb[3] - btb[1])) // 2 - 3
    draw.text((tx_btn + 1, ty_btn + 2), btn_txt, fill=(84, 52, 14, 150), font=f_btn_bold)
    draw.text((tx_btn, ty_btn), btn_txt, fill=(255, 252, 245, 255), font=f_btn_bold)

    # 7. Subtle footer signature
    foot_txt = "NAVER SMARTSTORE  ·  RUAH PICK OFFICIAL"
    fb = draw.textbbox((0, 0), foot_txt, font=f_foot)
    draw.text(
        ((width - (fb[2] - fb[0])) // 2, by0 + btn_h + 22),
        foot_txt,
        fill=(226, 206, 174, 115),
        font=f_foot,
    )

    canvas.convert("RGB").save(out_jpg_path, format="JPEG", quality=93)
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

    from app.config import get_settings

    is_cloud = get_settings().app_env == "production"
    # Cloud free-tier containers (Render 0.1 vCPU / 512MB RAM) OOM-kill under multi-input xfade or multi-threaded x264.
    # `-preset ultrafast -crf 20 -threads 1` keeps FFmpeg peak RAM < 100MB and finishes cleanly without OOM!
    v_preset = "ultrafast" if is_cloud else "fast"
    v_crf = "20" if is_cloud else "17"
    v_threads = ["-threads", "1"] if is_cloud else []
    enc_timeout = 240

    with tempfile.TemporaryDirectory(prefix="acs_master_film_") as tmp:
        tmp_dir = Path(tmp)
        norm_clips: list[Path] = []

        # 1. Normalize each live-action clip to exact resolution, 24fps, 44.1kHz stereo audio
        for idx, cp in enumerate(clip_paths):
            norm_mp4 = tmp_dir / f"act_{idx + 1}.mp4"
            probe_cp = subprocess.run([ffmpeg_bin, "-i", str(cp)], capture_output=True, text=True, timeout=15)
            has_audio = "Audio:" in (probe_cp.stderr or "")
            vf_norm = (
                f"scale={vid_w}:{vid_h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={vid_w}:{vid_h},fps=24,format=yuv420p,setsar=1"
            )
            if has_audio:
                norm_cmd = [
                    ffmpeg_bin,
                    "-y",
                    "-i",
                    str(cp),
                    "-vf",
                    vf_norm,
                    "-af",
                    "volume=0.25",
                    "-c:v",
                    "libx264",
                    "-preset",
                    v_preset,
                    "-crf",
                    v_crf,
                    *v_threads,
                    "-c:a",
                    "aac",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(norm_mp4),
                ]
            else:
                norm_cmd = [
                    ffmpeg_bin,
                    "-y",
                    "-i",
                    str(cp),
                    "-f",
                    "lavfi",
                    "-t",
                    "25",
                    "-i",
                    "anullsrc=r=44100:cl=stereo",
                    "-vf",
                    vf_norm,
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-shortest",
                    "-c:v",
                    "libx264",
                    "-preset",
                    v_preset,
                    "-crf",
                    v_crf,
                    *v_threads,
                    "-c:a",
                    "aac",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(norm_mp4),
                ]
            res = subprocess.run(norm_cmd, capture_output=True, text=True, timeout=enc_timeout)
            if res.returncode != 0 or not norm_mp4.exists():
                raise RuntimeError(f"클립 정규화 실패: {res.stderr[:220]}")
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
            drama_title=drama_title,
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
                "fps=24,format=yuv420p,setsar=1",
                "-c:v",
                "libx264",
                "-preset",
                v_preset,
                "-crf",
                v_crf,
                *v_threads,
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
            timeout=120,
        )
        norm_clips.append(outro_mp4)

        # 3. Join Act 1 + Act 2 + Ruah Pick CTA Outro with smooth cinematic cross-dissolve (xfade)
        #    (falls back to straight concat only for ultra-short clips < 1.2s)
        import re as _re

        def _probe_sec(media_path: Path) -> float:
            pr = subprocess.run([ffmpeg_bin, "-i", str(media_path)], capture_output=True, text=True, timeout=15)
            m = _re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", pr.stderr or "")
            if not m:
                return 0.0
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))

        clip_durs = [_probe_sec(p) for p in norm_clips]
        base_concat = tmp_dir / "base_concat.mp4"
        xfade_sec = 0.55
        used_xfade = False
        # Skip multi-input xfade on 512MB cloud containers (3-4 concurrent 720x1280 decoders exceed 512MB RAM -> OOM 502).
        # Stream-copy concat uses ~15MB RAM and finishes in <1s on Render; desktop keeps smooth 0.55s xfade!
        if (not is_cloud) and len(norm_clips) >= 2 and all(d >= 1.4 for d in clip_durs):
            xf_cmd = [ffmpeg_bin, "-y"]
            for p in norm_clips:
                xf_cmd.extend(["-i", str(p)])
            vf_parts: list[str] = []
            af_parts: list[str] = []
            cur_v_lbl = "[0:v]"
            cur_a_lbl = "[0:a]"
            cum_dur = clip_durs[0]
            for i in range(1, len(norm_clips)):
                offset = max(0.1, cum_dur - xfade_sec)
                nxt_v_lbl = f"[xv{i}]"
                nxt_a_lbl = f"[xa{i}]"
                vf_parts.append(
                    f"{cur_v_lbl}[{i}:v]xfade=transition=fade:duration={xfade_sec:.2f}:offset={offset:.3f}{nxt_v_lbl}"
                )
                af_parts.append(
                    f"{cur_a_lbl}[{i}:a]acrossfade=d={xfade_sec:.2f}:c1=tri:c2=tri{nxt_a_lbl}"
                )
                cur_v_lbl = nxt_v_lbl
                cur_a_lbl = nxt_a_lbl
                cum_dur = offset + clip_durs[i]

            xf_cmd.extend(
                [
                    "-filter_complex",
                    ";".join(vf_parts + af_parts),
                    "-map",
                    cur_v_lbl,
                    "-map",
                    cur_a_lbl,
                    "-c:v",
                    "libx264",
                    "-preset",
                    v_preset,
                    "-crf",
                    v_crf,
                    *v_threads,
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(base_concat),
                ]
            )
            try:
                xf_res = subprocess.run(xf_cmd, capture_output=True, text=True, timeout=enc_timeout)
                if xf_res.returncode == 0 and base_concat.exists() and base_concat.stat().st_size > 1000:
                    used_xfade = True
            except subprocess.TimeoutExpired:
                used_xfade = False

        if not used_xfade:
            concat_list = tmp_dir / "concat.txt"
            concat_list.write_text(
                "\n".join(f"file '{p.as_posix()}'" for p in norm_clips),
                encoding="utf-8",
            )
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

        # Probe actual concatenated duration via ffmpeg stderr so BGM always matches exact length
        probed_total = _probe_sec(base_concat)
        if probed_total > 0:
            total_duration = probed_total
            live_acts_sec = max(1.0, total_duration - outro_seconds)
        else:
            live_acts_sec = 8.0 * len(clip_paths)
            total_duration = live_acts_sec + outro_seconds

        # 4. Generate distinct product-tailored BGM WAV (dialogue TTS strictly opt-in, off by default)
        bgm_wav = generate_cinematic_bgm_wav(
            tmp_dir / "bgm.wav",
            duration_seconds=total_duration + 0.5,
            mood=bgm_mood,
            seed_key=product_name or drama_title,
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
        audio_chains: list[str] = []
        if dlg_input_idx is not None:
            audio_chains.append("[0:a]volume=0.20[amb]")
            audio_chains.append("[1:a]volume=0.26[bgm]")
            audio_chains.append(f"[{dlg_input_idx}:a]volume=1.25[dlg]")
            audio_chains.append(
                "[amb][bgm][dlg]amix=inputs=3:duration=first:normalize=0,alimiter=limit=0.95[aout]"
            )
        else:
            audio_chains.append("[0:a]volume=0.45[amb]")
            audio_chains.append("[1:a]volume=0.58[bgm]")
            audio_chains.append(
                "[amb][bgm]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]"
            )

        out_mp4_path.parent.mkdir(parents=True, exist_ok=True)
        if not plate_indices:
            # Pure-cinema mode: stream-copy video untouched (ZERO re-encoding blur/loss!) and mux mastered BGM
            cmd.extend(
                [
                    "-filter_complex",
                    ";".join(audio_chains),
                    "-map",
                    "0:v:0",
                    "-map",
                    "[aout]",
                    "-c:v",
                    "copy",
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
        else:
            filter_chains.extend(audio_chains)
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
                    v_preset,
                    "-crf",
                    v_crf,
                    *v_threads,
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
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=enc_timeout)
        if res.returncode != 0 or not out_mp4_path.exists():
            raise RuntimeError(f"최종 MP4 오디오·자막 마스터링 실패: {res.stderr[:280]}")

        return out_mp4_path, round(total_duration, 1)
