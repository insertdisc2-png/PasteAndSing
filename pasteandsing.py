import argparse
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

APP_TITLE = "PasteAndSing"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

RATIOS = {
    "1:1  (1080x1080)": (1080, 1080),
    "9:16  (1080x1920, Shorts/Reels)": (1080, 1920),
    "16:9  (1920x1080)": (1920, 1080),
}
THEMES = {
    "Light (black text)": False,
    "Dark (white text)": True,
}
STYLES = {
    "Apple Style (scroll + blur)": "apple",
    "Single Line (word fade-in)": "single_fade",
    "Single Line (karaoke)": "single_karaoke",
}
BG_FADES = {
    "None": "none",
    "Single (fade-in once)": "single",
    "Multiple (fade per item)": "multiple",
    "Crossfade (smooth blend)": "crossfade",
}
BG_CROPS = {
    "Full (Center)": "full_center",
    "Full (Top)": "full_top",
    "Full (Bottom)": "full_bottom",
    "Fit (Letterbox)": "fit",
    "Fit + Blur Fill": "fit_blur",
    "Stretch": "stretch",
}
OUTLINE_COLORS = {
    "Auto (contrast)": "auto",
    "Black": "black",
    "White": "white",
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".wmv", ".flv", ".gif"}


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(rel):
    base = getattr(sys, "_MEIPASS", None) or app_dir()
    return os.path.join(base, rel)


def normalize_out_path(out, audio):
    out = out.strip()
    base_name = os.path.splitext(os.path.basename(audio))[0] + "_lyric_video.mp4"
    if not out:
        return os.path.join(os.path.dirname(os.path.abspath(audio)), base_name)
    if os.path.isdir(out) or out.endswith(("/", "\\")):
        out = os.path.join(out, base_name)
    elif not os.path.splitext(out)[1]:
        out += ".mp4"
    return out


def is_image(path):
    return os.path.splitext(path)[1].lower() in IMAGE_EXTS


def is_media(path):
    ext = os.path.splitext(path)[1].lower()
    return ext in IMAGE_EXTS or ext in VIDEO_EXTS


def find_ffmpeg():
    for name in ("ffmpeg.exe", "ffmpeg"):
        p = os.path.join(app_dir(), name)
        if os.path.isfile(p):
            return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    return shutil.which("ffmpeg")


def find_font(user_path=""):
    cands = [
        user_path,
        resource_path(os.path.join("fonts", "Inter-Bold.otf")),
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for p in cands:
        if p and os.path.isfile(p):
            return p
    raise RuntimeError("Font not found. Place Inter-Bold.otf in the 'fonts' folder or choose a custom font.")


def decode_var_name(raw):
    if isinstance(raw, bytes):
        raw = raw.replace(b"\x00", b"")
        try:
            return raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            return raw.decode("latin-1", "replace").strip()
    return str(raw).strip()


def inspect_font_variations(font_path):
    """Return (named_styles, is_variable) for font_path."""
    if not font_path or not os.path.isfile(font_path):
        return [], False
    try:
        f = ImageFont.truetype(font_path, 32)
    except (OSError, ValueError):
        return [], False

    is_vf = False
    try:
        axes = f.get_variation_axes()
        if axes:
            is_vf = True
    except (OSError, NotImplementedError, ValueError):
        pass

    try:
        raw_names = f.get_variation_names()
    except (OSError, NotImplementedError, ValueError):
        return [], is_vf

    styles = []
    seen = set()
    for raw in raw_names:
        name = decode_var_name(raw)
        if name and name not in seen:
            seen.add(name)
            styles.append(name)
    if styles:
        is_vf = True
    return styles, is_vf


def get_font_variations(font_path):
    styles, _ = inspect_font_variations(font_path)
    return styles


def pick_default_variation(styles):
    if not styles:
        return ""
    for target in ("regular", "normal"):
        for s in styles:
            if s.lower() == target:
                return s
    return styles[0]


def apply_font_variation(font, style_name=""):
    """Apply a named variation style to a Pillow FreeTypeFont."""
    style_name = (style_name or "").strip()
    if not style_name:
        return None
    try:
        raw_names = font.get_variation_names()
    except (OSError, NotImplementedError, ValueError):
        return None
    if not raw_names:
        return None

    target_raw = None
    target_disp = None
    for raw in raw_names:
        disp = decode_var_name(raw)
        if disp == style_name:
            target_raw = raw
            target_disp = disp
            break
    if target_raw is None:
        low = style_name.lower()
        for raw in raw_names:
            disp = decode_var_name(raw)
            if disp.lower() == low:
                target_raw = raw
                target_disp = disp
                break
    if target_raw is None:
        avail = ", ".join(decode_var_name(n) for n in raw_names if decode_var_name(n))
        raise RuntimeError(
            f"Font style '{style_name}' not found in variable font. Available styles: {avail}"
        )
    try:
        font.set_variation_by_name(target_raw)
    except (OSError, NotImplementedError, ValueError) as e:
        raise RuntimeError(f"Could not apply font style '{target_disp}': {e}")
    return target_disp


def media_duration(ffmpeg, path):
    p = subprocess.run([ffmpeg, "-hide_banner", "-i", path], capture_output=True, creationflags=NOWIN)
    err = p.stderr.decode("utf-8", "replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if not m:
        return None
    val = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    return val if val > 0 else None


def audio_duration(ffmpeg, path):
    d = media_duration(ffmpeg, path)
    if d is None:
        raise RuntimeError("Could not read audio duration. Is the audio file valid?")
    return d


def fmt_time(s):
    return f"{int(s // 60)}:{s % 60:05.2f}"


TAG = re.compile(r"<(\d+):(\d+)(?:[.:](\d+))?>")
STAMP = re.compile(r"\[(\d+):(\d+)(?:[.:](\d+))?\]")
LEAD_STAMPS = re.compile(r"^(?:\s*\[\d+:\d+(?:[.:]\d+)?\])+")
LEAD_PREFIX = re.compile(r"^\s*(v\d+|bg)\s*:\s*", re.I)
BRACKET_PREFIX = re.compile(r"\[(bg|v\d+)\s*:\s*([^\]]*)\]", re.I)
INLINE_PREFIX = re.compile(r"(?<=\s)(v\d+|bg)\s*:\s*", re.I)


def to_sec(m, s, frac):
    v = int(m) * 60 + int(s)
    if frac:
        v += float("0." + frac)
    return v


def strip_prefixes(body, found=None):
    cur = body
    for _ in range(6):
        prev = cur
        while True:
            m = LEAD_PREFIX.match(cur)
            if not m:
                break
            if found is not None:
                found.add(m.group(1).lower())
            cur = cur[m.end():]

        def unwrap(m):
            if found is not None:
                found.add(m.group(1).lower())
            return m.group(2)

        cur = BRACKET_PREFIX.sub(unwrap, cur)
        if cur == prev:
            break
    if not TAG.search(cur):
        def drop_inline(m):
            if found is not None:
                found.add(m.group(1).lower())
            return ""

        cur = INLINE_PREFIX.sub(drop_inline, cur)
        cur = re.sub(r" {2,}", " ", cur)
    return cur


def parse_enhanced(body, found=None):
    parts = TAG.split(body)
    toks = [
        (to_sec(parts[i], parts[i + 1], parts[i + 2]), parts[i + 3])
        for i in range(1, len(parts), 4)
    ]
    words, cur = [], []
    open_end = False
    first_seen = False
    for j, (t, txt) in enumerate(toks):
        if txt == "":
            continue
        if not first_seen:
            cleaned = strip_prefixes(txt, found)
            if cleaned != txt:
                txt = cleaned
                if not txt.strip():
                    continue
            first_seen = True
        last = j + 1 >= len(toks)
        nxt = t + 0.5 if last else toks[j + 1][0]
        core = txt.strip()
        if not core:
            if cur:
                words.append(cur)
                cur = []
            continue
        if txt[0].isspace() and cur:
            words.append(cur)
            cur = []
        cur.append({"text": core, "start": t, "end": nxt if nxt > t else t + 0.05})
        if last:
            open_end = True
        if txt[-1].isspace():
            words.append(cur)
            cur = []
    if cur:
        words.append(cur)
    return words, open_end


def plain_words(text, start, nxt):
    toks = text.split()
    if not toks:
        return []
    chars = sum(len(w) for w in toks) or 1
    natural = max(1.2, 0.09 * chars)
    if nxt is None:
        dur = natural
    else:
        avail = max(0.3, nxt - start - 0.05)
        dur = avail if avail <= natural * 1.8 else natural * 1.2
    weights = [len(w) + 0.5 for w in toks]
    tot = sum(weights)
    t, words = start, []
    for w, wt in zip(toks, weights):
        d = dur * wt / tot
        words.append([{"text": w, "start": t, "end": t + d}])
        t += d
    return words


def parse_lyrics_info(text):
    entries = []
    prefixes = set()
    for raw in text.splitlines():
        raw = raw.strip().lstrip("\ufeff")
        lead = LEAD_STAMPS.match(raw)
        if not lead:
            continue
        stamps = [to_sec(*m) for m in STAMP.findall(lead.group(0))]
        lp = set()
        body = strip_prefixes(raw[lead.end():], lp)
        voice = next((v for v in ("v2", "bg", "v1") if v in lp), "v1")
        if TAG.search(body):
            words, open_end = parse_enhanced(body, lp)
            if words:
                voice = next((v for v in ("v2", "bg", "v1") if v in lp), voice)
                entries.append({
                    "start": words[0][0]["start"],
                    "words": words,
                    "open_end": open_end,
                    "text": None,
                    "kind": "karaoke",
                    "voice": voice,
                })
        else:
            cleaned = body.strip()
            for s in stamps:
                entries.append({
                    "start": s,
                    "words": None,
                    "text": cleaned,
                    "kind": "plain",
                    "voice": voice,
                })
        prefixes.update(lp)
    entries.sort(key=lambda e: e["start"])

    lines = []
    n_ent = len(entries)
    for i, e in enumerate(entries):
        nxt = entries[i + 1]["start"] if i + 1 < n_ent else None
        if e["words"] is not None:
            words = e["words"]
            if e["open_end"]:
                last = words[-1][-1]
                cap = last["start"] + 1.0
                nxt_strict = None
                for k in range(i + 1, n_ent):
                    if entries[k]["start"] > last["start"] + 0.01:
                        nxt_strict = entries[k]["start"]
                        break
                last["end"] = min(cap, nxt_strict) if nxt_strict is not None else cap
        else:
            if not e["text"]:
                continue
            nxt_strict = None
            for k in range(i + 1, n_ent):
                if entries[k]["start"] > e["start"] + 0.01:
                    nxt_strict = entries[k]["start"]
                    break
            words = plain_words(e["text"], e["start"], nxt_strict if nxt_strict is not None else nxt)
            if not words:
                continue
        lines.append({
            "start": words[0][0]["start"],
            "end": words[-1][-1]["end"],
            "words": words,
            "kind": e["kind"],
            "voice": e.get("voice", "v1"),
        })
    return lines, sorted(prefixes)


def parse_lyrics(text):
    lines, _ = parse_lyrics_info(text)
    return lines


CENSOR = [
    (re.compile(r"fuck", re.I), (1,)),
    (re.compile(r"shit", re.I), (2,)),
    (re.compile(r"bitch", re.I), (1,)),
    (re.compile(r"\bass\b", re.I), (1, 2)),
    (re.compile(r"dick", re.I), (1,)),
    (re.compile(r"pussy", re.I), (1,)),
]


def censor(text):
    for rx, idxs in CENSOR:
        def sub(m, idxs=idxs):
            chars = list(m.group(0))
            for i in idxs:
                chars[i] = "*"
            return "".join(chars)
        text = rx.sub(sub, text)
    return text


def apply_censor(lines):
    for ln in lines:
        for w in ln["words"]:
            for s in w:
                s["text"] = censor(s["text"])


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def ease_out_cubic(x):
    x = min(max(x, 0.0), 1.0)
    t = 1.0 - x
    return 1.0 - (t ** 3)


def shift_subpix_x(arr, frac):
    if arr is None or frac <= 1e-4:
        return arr
    out = np.empty_like(arr)
    out[:, 0] = arr[:, 0] * (1.0 - frac)
    out[:, 1:] = arr[:, 1:] * (1.0 - frac) + arr[:, :-1] * frac
    return out


class Renderer:
    LEAD = 0.35
    TRANS = 0.65
    WORD_FADE = 0.22       # Durasi fade-in opacity per kata (halus dengan smoothstep)
    SHIFT_LEAD = 0.30      # Mulai buka ruang ~300ms sebelum kata baru muncul (glide kontinu antar kata)
    SHIFT_DUR = 0.60       # Durasi smoothstep glide per kata (overlap halus, aman buat jeda panjang)
    ROW_SHIFT_LEAD = 0.28  # Mulai angkat baris atas sebelum baris ke-2 (hasil wrap) muncul
    ROW_SHIFT_DUR = 0.34   # Durasi transisi tinggi dinamis untuk baris yang kebungkus
    LINE_GAP = 0.00        # Tanpa kedip putih kosong antar baris
    PRE_SHOW = 0.35

    def __init__(
        self,
        lines,
        W,
        H,
        font_path,
        font_size,
        dark=False,
        style="apple",
        alpha_only=False,
        outline_px=0,
        outline_color="auto",
        t_end=None,
        font_style="",
    ):
        self.W, self.H = W, H
        self.dark = bool(dark)
        self.style = style
        self.outline_px = max(0, int(round(outline_px or 0)))
        self.alpha_only = bool(alpha_only) and self.outline_px == 0
        self.use_rgba = bool(alpha_only) and self.outline_px > 0
        self.fg, self.bg = (1.0, 0.0) if dark else (0.0, 1.0)
        if outline_color == "black":
            self.stroke_val = 0.0
        elif outline_color == "white":
            self.stroke_val = 1.0
        else:
            self.stroke_val = 1.0 - self.fg
        self.t_end = t_end

        fs = font_size
        s = fs / 80.0
        self.fs = fs
        self.margin = max(round(W * 0.083), self.outline_px + 8)
        self.line_h = round(fs * 1.2)
        self.gap = round(fs * 0.375)
        self.pad = round(fs * 0.375) + self.outline_px
        self.anchor = round(H * 0.278)
        self.feather = max(4, round(fs * 0.425))
        self.overhang = max(self.outline_px + 4, round(fs * 0.35))
        self.blur = [0, 3 * s, 5.5 * s, 8 * s]
        self.font = ImageFont.truetype(font_path, fs)
        self.font_style = apply_font_variation(self.font, font_style)
        self.v2_scale = 0.52  # ~50-55% ukuran v1 seperti di video referensi
        self.v2_alpha = 0.90  # putih lembut, tidak redup abu-abu
        self.v2_gap = max(2, round(fs * 0.14))  # jarak rapat antara v1 dan v2
        fs2 = max(12, round(fs * self.v2_scale))
        self.font_v2 = ImageFont.truetype(font_path, fs2)
        apply_font_variation(self.font_v2, font_style)
        self.line_h_v2 = round(fs2 * 1.2)
        self.lines = lines
        self.starts = [ln["start"] for ln in lines]

        if self.style == "apple":
            self._layout_apple()
            self.layout_y = [ln["layout_y"] for ln in lines]
        else:
            self._layout_single()
            self._build_single_windows()

    def _wrap_line(self, ln, maxw, font=None):
        font = font or self.font
        wtexts = ["".join(s["text"] for s in w) for w in ln["words"]]
        rows, cur = [], []
        for wi in range(len(ln["words"])):
            trial = " ".join(wtexts[i] for i in cur + [wi])
            if cur and font.getlength(trial) > maxw:
                rows.append(cur)
                cur = [wi]
            else:
                cur.append(wi)
        rows.append(cur)
        return wtexts, rows

    def _layout_apple(self):
        W, pad, line_h, font = self.W, self.pad, self.line_h, self.font
        ox = self.outline_px
        maxw = W - 2 * self.margin
        y_cursor = 0
        for ln in self.lines:
            wtexts, rows = self._wrap_line(ln, maxw)
            h = pad * 2 + len(rows) * line_h
            img_f = Image.new("L", (W, h), 0)
            df = ImageDraw.Draw(img_f)
            img_s = Image.new("L", (W, h), 0) if ox > 0 else None
            ds = ImageDraw.Draw(img_s) if ox > 0 else None
            row_info = []
            for r, widx in enumerate(rows):
                rtext = " ".join(wtexts[i] for i in widx)
                y_text = pad + r * line_h
                df.text((self.margin, y_text), rtext, font=font, fill=255)
                if ds is not None:
                    ds.text((self.margin, y_text), rtext, font=font, fill=255, stroke_width=ox, stroke_fill=255)
                y0 = 0 if r == 0 else y_text
                y1 = h if r == len(rows) - 1 else pad + (r + 1) * line_h
                segs, prefix = [], ""
                for n, wi in enumerate(widx):
                    if n > 0:
                        prefix += " "
                    for sg in ln["words"][wi]:
                        x0 = self.margin + font.getlength(prefix)
                        prefix += sg["text"]
                        x1 = self.margin + font.getlength(prefix)
                        segs.append((x0, x1, sg["start"], sg["end"]))
                row_info.append((y0, y1, segs))
            ln["h"] = h
            ln["rows"] = row_info
            ln["img_f"] = img_f
            ln["img_s"] = img_s
            ln["lv_f"] = {}
            ln["lv_s"] = {}
            ln["layout_y"] = y_cursor
            y_cursor += len(rows) * line_h + self.gap

    def _layout_single(self):
        W, pad, ov = self.W, self.pad, self.overhang
        maxw = W - 2 * self.margin
        for ln in self.lines:
            is_v2 = ln.get("voice") == "v2"
            font = self.font_v2 if is_v2 else self.font
            line_h = self.line_h_v2 if is_v2 else self.line_h
            ox = (max(1, round(self.outline_px * self.v2_scale)) if self.outline_px > 0 else 0) if is_v2 else self.outline_px
            ln["alpha_mul"] = self.v2_alpha if is_v2 else 1.0
            wtexts, rows = self._wrap_line(ln, maxw, font=font)
            block_h = len(rows) * line_h
            h = pad * 2 + block_h
            ln["h"] = h
            ln["block_h"] = block_h
            ln["line_h"] = line_h
            if self.style == "single_karaoke":
                img_f = Image.new("L", (W, h), 0)
                df = ImageDraw.Draw(img_f)
                img_s = Image.new("L", (W, h), 0) if ox > 0 else None
                ds = ImageDraw.Draw(img_s) if ox > 0 else None
                row_info = []
                for r, widx in enumerate(rows):
                    rtext = " ".join(wtexts[i] for i in widx)
                    rw = font.getlength(rtext)
                    rx = (W - rw) / 2.0
                    y_text = pad + r * line_h
                    df.text((rx, y_text), rtext, font=font, fill=255)
                    if ds is not None:
                        ds.text((rx, y_text), rtext, font=font, fill=255, stroke_width=ox, stroke_fill=255)
                    y0 = 0 if r == 0 else y_text
                    y1 = h if r == len(rows) - 1 else pad + (r + 1) * line_h
                    segs, prefix = [], ""
                    for n, wi in enumerate(widx):
                        if n > 0:
                            prefix += " "
                        for sg in ln["words"][wi]:
                            x0 = rx + font.getlength(prefix)
                            prefix += sg["text"]
                            x1 = rx + font.getlength(prefix)
                            segs.append((x0, x1, sg["start"], sg["end"]))
                    row_info.append((y0, y1, segs))
                ln["img_f"] = np.asarray(img_f, dtype=np.float32) / 255.0
                ln["img_s"] = (np.asarray(img_s, dtype=np.float32) / 255.0) if img_s is not None else None
                ln["rows"] = row_info
            else:
                row_items = []
                for r, widx in enumerate(rows):
                    rtext = " ".join(wtexts[i] for i in widx)
                    rw = font.getlength(rtext)
                    rx = (W - rw) / 2.0
                    y_text = pad + r * line_h
                    wlist = []
                    prefix = ""
                    prev_pw = 0.0
                    for n, wi in enumerate(widx):
                        if n > 0:
                            prefix += " "
                        wtxt = wtexts[wi]
                        wx = rx + font.getlength(prefix)
                        ww = font.getlength(wtxt)
                        prefix += wtxt
                        cur_pw = font.getlength(prefix)
                        dw = cur_pw - prev_pw
                        prev_pw = cur_pw

                        box_x0 = max(0, int(np.floor(wx - ov)))
                        box_x1 = min(W, int(np.ceil(wx + ww + ov)))
                        box_y0 = max(0, int(np.floor(y_text - pad)))
                        box_y1 = min(h, int(np.ceil(y_text + line_h + pad)))
                        bw = max(1, box_x1 - box_x0)
                        bh = max(1, box_y1 - box_y0)
                        w_f = Image.new("L", (bw, bh), 0)
                        ImageDraw.Draw(w_f).text((wx - box_x0, y_text - box_y0), wtxt, font=font, fill=255)
                        w_s = None
                        if ox > 0:
                            w_s = Image.new("L", (bw, bh), 0)
                            ImageDraw.Draw(w_s).text(
                                (wx - box_x0, y_text - box_y0),
                                wtxt,
                                font=font,
                                fill=255,
                                stroke_width=ox,
                                stroke_fill=255,
                            )
                        w_start = ln["words"][wi][0]["start"]
                        w_end = ln["words"][wi][-1]["end"]
                        wlist.append({
                            "x0": box_x0,
                            "y0": box_y0,
                            "x1": box_x0 + bw,
                            "y1": box_y0 + bh,
                            "dw": dw,
                            "f": np.asarray(w_f, dtype=np.float32) / 255.0,
                            "s": (np.asarray(w_s, dtype=np.float32) / 255.0) if w_s is not None else None,
                            "start": w_start,
                            "end": w_end,
                        })
                    row_items.append({"rx": rx, "rw": rw, "words": wlist})
                ln["row_items"] = row_items

    def _build_single_windows(self):
        groups = []
        for ln in self.lines:
            if groups and abs(ln["start"] - groups[-1][0]["start"]) < 0.05:
                groups[-1].append(ln)
            else:
                groups.append([ln])
        self.groups = []
        ng = len(groups)
        for gi, g in enumerate(groups):
            g_start = min(ln["start"] for ln in g)
            g_end = max(ln["end"] for ln in g)
            prev_end = max(ln["end"] for ln in groups[gi - 1]) if gi > 0 else 0.0
            next_start = min(ln["start"] for ln in groups[gi + 1]) if gi + 1 < ng else None
            if self.style == "single_karaoke":
                gap_prev = max(0.0, g_start - prev_end)
                vis_start = g_start - min(self.PRE_SHOW, gap_prev * 0.5)
                fade_in = 0.18 if gap_prev > 0.25 else 0.0
            else:
                vis_start = g_start
                fade_in = 0.0
            if next_start is not None:
                if next_start - g_end > 2.5:
                    vis_end = g_end + 1.8
                    fade_out = 0.45
                else:
                    if self.style == "single_fade" and (next_start - g_start) > 0.25:
                        vis_end = next_start - self.LINE_GAP
                    else:
                        vis_end = next_start
                    fade_out = min(0.10, max(0.0, (vis_end - g_start) * 0.15))
            else:
                if self.t_end is not None and self.t_end > g_end:
                    hold = min(2.0, max(0.4, self.t_end - g_end))
                else:
                    hold = 2.0
                vis_end = g_end + hold
                fade_out = min(0.6, max(0.15, hold * 0.4))
            self.groups.append({
                "lines": g,
                "start": g_start,
                "end": g_end,
                "vis_start": vis_start,
                "vis_end": vis_end,
                "fade_in": fade_in,
                "fade_out": fade_out,
            })

    def _level(self, ln, idx, is_stroke=False):
        lv = ln["lv_s"] if is_stroke else ln["lv_f"]
        if idx not in lv:
            rad = self.blur[idx]
            src = ln["img_s"] if is_stroke else ln["img_f"]
            im = src if rad == 0 else src.filter(ImageFilter.GaussianBlur(rad))
            lv[idx] = np.asarray(im, dtype=np.uint8)
        return lv[idx]

    def position(self, t):
        p = 0.0
        for k in range(1, len(self.starts)):
            p += ease((t - (self.starts[k] - self.LEAD)) / self.TRANS)
        return p

    def _row_mask(self, t, segs, pad_ends=False):
        W = self.W
        arr = np.zeros(W, dtype=np.float32)
        F = self.feather
        n_segs = len(segs)
        for idx, (x0, x1, s, e) in enumerate(segs):
            p = (t - s) / max(e - s, 1e-4)
            if p <= 0:
                continue
            a = max(0, int(x0))
            b = min(W, int(np.ceil(x1)))
            if pad_ends:
                if idx == 0:
                    a = 0
                if idx == n_segs - 1:
                    b = W
            if b <= a:
                continue
            if p >= 1:
                arr[a:b] = 1.0
                continue
            edge = x0 + p * (x1 - x0 + F)
            xs = np.arange(a, b, dtype=np.float32)
            vals = np.clip((edge - xs) / F, 0, 1)
            if pad_ends and idx == 0 and a < int(x0):
                vals[xs < x0] = vals[min(len(vals) - 1, max(0, int(x0) - a))]
            arr[a:b] = np.maximum(arr[a:b], vals)
        return arr

    def _pack_rgba(self, lum_buf, a_buf):
        out_a = np.clip(a_buf, 0.0, 1.0)
        safe_a = np.where(out_a > 1e-5, out_a, 1.0)
        out_l = np.clip(np.where(out_a > 1e-5, lum_buf / safe_a, 0.0), 0.0, 1.0)
        lu = (out_l * 255.0 + 0.5).astype(np.uint8)
        au = (out_a * 255.0 + 0.5).astype(np.uint8)
        out = np.empty((self.H, self.W, 4), dtype=np.uint8)
        out[..., 0] = lu
        out[..., 1] = lu
        out[..., 2] = lu
        out[..., 3] = au
        return out.tobytes()

    def _blend_rgba_region(self, lum_reg, a_reg, cov_f, cov_s, op):
        a_src = cov_s * op
        border = np.maximum(cov_s - cov_f, 0.0)
        p_src = (self.fg * cov_f + self.stroke_val * border) * op
        inv = 1.0 - a_src
        lum_reg *= inv
        lum_reg += p_src
        a_reg *= inv
        a_reg += a_src

    def _frame_apple(self, t):
        W, H, pad = self.W, self.H, self.pad
        pos = self.position(t)
        n = len(self.lines)
        i = min(int(pos), n - 1)
        f = pos - i
        j = min(i + 1, n - 1)
        scroll_y = self.layout_y[i] + f * (self.layout_y[j] - self.layout_y[i])
        last_lv = len(self.blur) - 1

        if self.use_rgba:
            lum_buf = np.zeros((H, W), dtype=np.float32)
            a_buf = np.zeros((H, W), dtype=np.float32)
        elif self.alpha_only:
            canvas = np.zeros((H, W), dtype=np.float32)
        else:
            canvas = np.full((H, W), self.bg, dtype=np.float32)

        pad_ends = self.outline_px > 0
        for k, ln in enumerate(self.lines):
            dist = abs(pos - k)
            top = int(round(ln["layout_y"] - scroll_y + self.anchor)) - pad
            h = ln["h"]
            if top >= H or top + h <= 0:
                if dist > 6 and (ln["lv_f"] or ln["lv_s"]):
                    ln["lv_f"].clear()
                    ln["lv_s"].clear()
                continue
            ys, ye = max(0, top), min(H, top + h)
            a, b = ys - top, ye - top

            dd = min(dist, last_lv)
            lo = int(dd)
            hi = min(lo + 1, last_lv)
            fr = dd - lo

            cov_f = self._level(ln, lo, False)[a:b].astype(np.float32)
            if fr > 0 and hi != lo:
                cov_f = cov_f * (1.0 - fr) + self._level(ln, hi, False)[a:b].astype(np.float32) * fr
            cov_f /= 255.0

            dim = 0.32 - 0.06 * min(max(dist - 1, 0), 3)
            wgt = max(0.0, 1.0 - dist)
            if wgt > 0:
                mask = np.zeros((h, W), dtype=np.float32)
                for y0, y1, segs in ln["rows"]:
                    mask[y0:y1, :] = self._row_mask(t, segs, pad_ends=pad_ends)[None, :]
                op = dim + (1.0 - dim) * wgt * mask[a:b]
            else:
                op = dim

            if self.use_rgba:
                cov_s = self._level(ln, lo, True)[a:b].astype(np.float32)
                if fr > 0 and hi != lo:
                    cov_s = cov_s * (1.0 - fr) + self._level(ln, hi, True)[a:b].astype(np.float32) * fr
                cov_s /= 255.0
                self._blend_rgba_region(lum_buf[ys:ye], a_buf[ys:ye], cov_f, cov_s, op)
            elif self.alpha_only:
                a_src = cov_f * op
                reg = canvas[ys:ye]
                reg *= (1.0 - a_src)
                reg += a_src
            else:
                reg = canvas[ys:ye]
                reg += (self.fg - reg) * (cov_f * op)

        if self.use_rgba:
            return self._pack_rgba(lum_buf, a_buf)
        return (np.clip(canvas, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8).tobytes()

    def _frame_single(self, t):
        W, H, pad = self.W, self.H, self.pad
        if self.use_rgba:
            lum_buf = np.zeros((H, W), dtype=np.float32)
            a_buf = np.zeros((H, W), dtype=np.float32)
        elif self.alpha_only:
            canvas = np.zeros((H, W), dtype=np.float32)
        else:
            canvas = np.full((H, W), self.bg, dtype=np.float32)

        active = None
        for g in self.groups:
            if g["vis_start"] <= t < g["vis_end"]:
                active = g
                break

        if active is not None:
            g_alpha = 1.0
            if active["fade_in"] > 0 and t < active["vis_start"] + active["fade_in"]:
                g_alpha *= ease((t - active["vis_start"]) / active["fade_in"])
            if active["fade_out"] > 0 and t > active["vis_end"] - active["fade_out"]:
                g_alpha *= ease((active["vis_end"] - t) / active["fade_out"])

            if g_alpha > 1e-4:
                glines = sorted(active["lines"], key=lambda l: 1 if l.get("voice") == "v2" else 0)
                gaps = [
                    self.v2_gap if (glines[i + 1].get("voice") == "v2" and glines[i].get("voice") != "v2") else self.gap
                    for i in range(len(glines) - 1)
                ]
                eff_hs = []
                for ln in glines:
                    if self.style == "single_karaoke":
                        eff_hs.append(ln["block_h"])
                    else:
                        row_items = ln["row_items"]
                        if not row_items:
                            eff_hs.append(0.0)
                        else:
                            n_vis = 1.0
                            for r_idx in range(1, len(row_items)):
                                w_first = row_items[r_idx]["words"]
                                if w_first:
                                    t_r = w_first[0]["start"]
                                    n_vis += ease((t - (t_r - self.ROW_SHIFT_LEAD)) / max(self.ROW_SHIFT_DUR, 1e-4))
                            eff_hs.append(n_vis * ln["line_h"])
                total_h = sum(eff_hs) + sum(gaps)
                y_cur = (H - total_h) / 2.0
                for li, ln in enumerate(glines):
                    top = int(round(y_cur)) - pad
                    h = ln["h"]
                    y_cur += eff_hs[li] + (gaps[li] if li < len(gaps) else 0)
                    ys, ye = max(0, top), min(H, top + h)
                    if ye <= ys:
                        continue
                    a, b = ys - top, ye - top
                    l_alpha = g_alpha * ln.get("alpha_mul", 1.0)

                    if self.style == "single_karaoke":
                        cov_f = ln["img_f"][a:b]
                        dim = 0.32
                        mask = np.zeros((h, W), dtype=np.float32)
                        for y0, y1, segs in ln["rows"]:
                            mask[y0:y1, :] = self._row_mask(t, segs, pad_ends=True)[None, :]
                        op = (dim + (1.0 - dim) * mask[a:b]) * l_alpha
                        if self.use_rgba:
                            self._blend_rgba_region(lum_buf[ys:ye], a_buf[ys:ye], cov_f, ln["img_s"][a:b], op)
                        elif self.alpha_only:
                            a_src = cov_f * op
                            reg = canvas[ys:ye]
                            reg *= (1.0 - a_src)
                            reg += a_src
                        else:
                            reg = canvas[ys:ye]
                            reg += (self.fg - reg) * (cov_f * op)
                    else:
                        for row in ln["row_items"]:
                            wlist = row["words"]
                            if not wlist or t < wlist[0]["start"]:
                                continue

                            cur_w = 0.0
                            for idx, wi in enumerate(wlist):
                                if idx == 0:
                                    cur_w += wi["dw"]
                                    continue
                                t_shift = wi["start"] - self.SHIFT_LEAD
                                if t >= t_shift:
                                    if self.SHIFT_DUR <= 1e-4:
                                        p_shift = 1.0
                                    else:
                                        p_shift = ease((t - t_shift) / self.SHIFT_DUR)
                                    cur_w += p_shift * wi["dw"]
                            if cur_w <= 1e-4:
                                continue

                            dx_f = (W - cur_w) / 2.0 - row["rx"]
                            dx_i = int(np.floor(dx_f))
                            dx_frac = dx_f - dx_i

                            for wi in wlist:
                                if t < wi["start"]:
                                    continue
                                raw_p = (t - wi["start"]) / max(self.WORD_FADE, 1e-4)
                                w_alpha = ease(raw_p) * l_alpha
                                if w_alpha <= 1e-4:
                                    continue

                                wx0_s = wi["x0"] + dx_i
                                wx1_s = wi["x1"] + dx_i
                                wy0_s = top + wi["y0"]
                                wy1_s = top + wi["y1"]

                                wxs, wxe = max(0, wx0_s), min(W, wx1_s)
                                wys, wye = max(0, wy0_s), min(H, wy1_s)
                                if wxe <= wxs or wye <= wys:
                                    continue

                                xa, xb = wxs - wx0_s, wxe - wx0_s
                                wa, wb = wys - wy0_s, wye - wy0_s

                                cov_f = shift_subpix_x(wi["f"][wa:wb], dx_frac)[:, xa:xb]
                                if self.use_rgba:
                                    cov_s = shift_subpix_x(wi["s"][wa:wb], dx_frac)[:, xa:xb]
                                    self._blend_rgba_region(
                                        lum_buf[wys:wye, wxs:wxe],
                                        a_buf[wys:wye, wxs:wxe],
                                        cov_f,
                                        cov_s,
                                        w_alpha,
                                    )
                                elif self.alpha_only:
                                    a_src = cov_f * w_alpha
                                    reg = canvas[wys:wye, wxs:wxe]
                                    reg *= (1.0 - a_src)
                                    reg += a_src
                                else:
                                    reg = canvas[wys:wye, wxs:wxe]
                                    reg += (self.fg - reg) * (cov_f * w_alpha)

        if self.use_rgba:
            return self._pack_rgba(lum_buf, a_buf)
        return (np.clip(canvas, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8).tobytes()

    def frame(self, t):
        if self.style == "apple":
            return self._frame_apple(t)
        return self._frame_single(t)


def crop_filter_chain(crop_mode, W, H, src, dst):
    if crop_mode == "full_top":
        return f"[{src}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}:(iw-{W})/2:0,setsar=1,format=yuv420p[{dst}]"
    if crop_mode == "full_bottom":
        return f"[{src}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}:(iw-{W})/2:ih-{H},setsar=1,format=yuv420p[{dst}]"
    if crop_mode == "fit":
        return f"[{src}]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p[{dst}]"
    if crop_mode == "stretch":
        return f"[{src}]scale={W}:{H},setsar=1,format=yuv420p[{dst}]"
    if crop_mode == "fit_blur":
        return (
            f"[{src}]split=2[{dst}a][{dst}b];"
            f"[{dst}a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=24,setsar=1,format=yuv420p[{dst}bl];"
            f"[{dst}b]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1,format=yuv420p[{dst}fg];"
            f"[{dst}bl][{dst}fg]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[{dst}]"
        )
    return f"[{src}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,format=yuv420p[{dst}]"


def style_post_filters(bg_blur, bg_dim):
    parts = []
    if bg_blur and bg_blur > 0:
        parts.append(f"gblur=sigma={bg_blur:.2f}")
    if bg_dim and bg_dim > 0:
        a = min(max(bg_dim / 100.0, 0.0), 0.95)
        parts.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=black@{a:.3f}:t=fill")
    return parts


class Cancelled(Exception):
    pass


def run_ffmpeg_wait(cmd, cancel=None):
    ff = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NOWIN)
    err_buf = []
    t = threading.Thread(target=lambda: err_buf.append(ff.stderr.read()), daemon=True)
    t.start()
    while ff.poll() is None:
        if cancel is not None and cancel.is_set():
            ff.kill()
            ff.wait()
            raise Cancelled()
        time.sleep(0.1)
    t.join(timeout=2.0)
    if ff.returncode != 0:
        msg = b"".join(err_buf).decode("utf-8", "replace").strip()
        raise RuntimeError("ffmpeg background error: " + (msg or "unknown error"))


def _append_bg_global_fades(ops, dur, fade_dur, bg_fade_in, bg_fade_out):
    if fade_dur <= 0:
        return
    fd = min(fade_dur, dur)
    if bg_fade_in:
        ops.append(f"fade=t=in:st=0:d={fd:.3f}")
    if bg_fade_out:
        ops.append(f"fade=t=out:st={max(0.0, dur - fd):.3f}:d={fd:.3f}")


def prepare_background(ffmpeg, bg_files, W, H, fps, dur, opts, tmp_dir, log=print, cancel=None):
    item_dur = max(0.5, float(opts.get("bg_item_dur") or 5.0))
    fade_mode = opts.get("bg_fade_mode") or "none"
    fade_dur = max(0.0, float(opts.get("bg_fade_dur") or 0.0))
    bg_fade_in = bool(opts.get("bg_fade_in", False))
    bg_fade_out = bool(opts.get("bg_fade_out", False))
    crop_mode = opts.get("bg_crop") or "full_center"
    bg_dim = max(0.0, min(95.0, float(opts.get("bg_dim") or 0.0)))
    bg_blur = max(0.0, min(40.0, float(opts.get("bg_blur") or 0.0)))

    post = style_post_filters(bg_blur, bg_dim)
    post_str = ("," + ",".join(post)) if post else ""

    n = len(bg_files)
    if n == 1 and is_image(bg_files[0]):
        in_args = ["-loop", "1", "-framerate", str(fps), "-t", f"{dur + 0.5:.3f}", "-i", bg_files[0]]
        f_chain = [
            f"[1:v]fps={fps},trim=duration={dur:.3f},setpts=PTS-STARTPTS[braw]",
            crop_filter_chain(crop_mode, W, H, "braw", "bcrop"),
        ]
        end_ops = list(post)
        if bg_fade_in or bg_fade_out:
            _append_bg_global_fades(end_ops, dur, fade_dur, bg_fade_in, bg_fade_out)
        elif fade_mode != "none" and fade_dur > 0:
            fd = min(fade_dur, dur)
            end_ops.append(f"fade=t=in:st=0:d={fd:.3f}")
        end_ops.append("format=yuv420p")
        f_chain.append(f"[bcrop]{','.join(end_ops)}[bg]")
        return in_args, f_chain

    if n == 1:
        vd = media_duration(ffmpeg, bg_files[0])
        if fade_mode in ("none", "single") or fade_dur <= 0 or vd is None or dur <= vd + 0.05:
            in_args = ["-stream_loop", "-1", "-i", bg_files[0]]
            f_chain = [
                f"[1:v]fps={fps},trim=duration={dur:.3f},setpts=PTS-STARTPTS[braw]",
                crop_filter_chain(crop_mode, W, H, "braw", "bcrop"),
            ]
            end_ops = list(post)
            if bg_fade_in or bg_fade_out:
                _append_bg_global_fades(end_ops, dur, fade_dur, bg_fade_in, bg_fade_out)
            elif fade_mode != "none" and fade_dur > 0:
                fd = min(fade_dur, dur)
                end_ops.append(f"fade=t=in:st=0:d={fd:.3f}")
            end_ops.append("format=yuv420p")
            f_chain.append(f"[bcrop]{','.join(end_ops)}[bg]")
            return in_args, f_chain

        loop_path = os.path.join(tmp_dir, "bg_loop.mp4")
        f_item = max(8, int(round(vd * fps)))
        if fade_mode == "crossfade":
            f_fade = max(2, min(int(round(fade_dur * fps)), int(f_item * 0.4)))
            f_step = f_item - f_fade
            if f_step <= f_fade:
                fade_mode = "multiple"
            else:
                eff_fd = f_fade / fps
                log("Preparing seamless crossfade video loop...")
                fg = [
                    f"[0:v]fps={fps},trim=start_frame=0:end_frame={f_item},setpts=PTS-STARTPTS[r0]",
                    crop_filter_chain(crop_mode, W, H, "r0", "c0"),
                    f"[c0]settb=1/{fps},format=yuv420p,setsar=1{post_str},split=3[rh][rb][rt]",
                    f"[rh]trim=start_frame=0:end_frame={f_fade},setpts=PTS-STARTPTS,settb=1/{fps}[head]",
                    f"[rb]trim=start_frame={f_fade}:end_frame={f_step},setpts=PTS-STARTPTS,settb=1/{fps}[body]",
                    f"[rt]trim=start_frame={f_step}:end_frame={f_item},setpts=PTS-STARTPTS,settb=1/{fps}[tail]",
                    f"[tail][head]xfade=transition=fade:duration={eff_fd:.6f}:offset=0,settb=1/{fps},format=yuv420p,setsar=1[seam]",
                    "[body][seam]concat=n=2:v=1:a=0,format=yuv420p[outv]",
                ]
                cmd = [
                    ffmpeg, "-y", "-loglevel", "error",
                    "-stream_loop", "-1", "-i", bg_files[0],
                    "-filter_complex", ";".join(fg),
                    "-map", "[outv]", "-an", "-r", str(fps),
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "14", "-pix_fmt", "yuv420p",
                    loop_path,
                ]
                run_ffmpeg_wait(cmd, cancel=cancel)
                in_args = ["-stream_loop", "-1", "-i", loop_path]
                end_ops = [f"fps={fps}", f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS"]
                if bg_fade_in or bg_fade_out:
                    _append_bg_global_fades(end_ops, dur, fade_dur, bg_fade_in, bg_fade_out)
                else:
                    end_ops.append(f"fade=t=in:st=0:d={min(eff_fd, dur):.3f}")
                end_ops.append("format=yuv420p")
                f_chain = [f"[1:v]{','.join(end_ops)}[bg]"]
                return in_args, f_chain

        eff_vd = f_item / fps
        fd = min(fade_dur, eff_vd * 0.45)
        log("Preparing looping video with fade-in/out...")
        fg = [
            f"[0:v]fps={fps},trim=start_frame=0:end_frame={f_item},setpts=PTS-STARTPTS[r0]",
            crop_filter_chain(crop_mode, W, H, "r0", "c0"),
            f"[c0]format=yuv420p{post_str},fade=t=in:st=0:d={fd:.3f},fade=t=out:st={max(0.0, eff_vd - fd):.3f}:d={fd:.3f},format=yuv420p[outv]",
        ]
        cmd = [
            ffmpeg, "-y", "-loglevel", "error",
            "-stream_loop", "-1", "-i", bg_files[0],
            "-filter_complex", ";".join(fg),
            "-map", "[outv]", "-an", "-r", str(fps),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "14", "-pix_fmt", "yuv420p",
            loop_path,
        ]
        run_ffmpeg_wait(cmd, cancel=cancel)
        in_args = ["-stream_loop", "-1", "-i", loop_path]
        end_ops = [f"fps={fps}", f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS"]
        _append_bg_global_fades(end_ops, dur, fade_dur, bg_fade_in, bg_fade_out)
        end_ops.append("format=yuv420p")
        f_chain = [f"[1:v]{','.join(end_ops)}[bg]"]
        return in_args, f_chain

    use_xfade = fade_mode == "crossfade" and fade_dur > 0
    f_item = max(8, int(round(item_dur * fps)))
    if use_xfade:
        f_fade = max(2, min(int(round(fade_dur * fps)), int(f_item * 0.4)))
        if f_item <= f_fade * 2:
            f_item = f_fade * 2 + 2
        f_step = f_item - f_fade
        eff_fd = f_fade / fps
    else:
        f_fade = 0
        f_step = f_item
        eff_fd = min(fade_dur, (f_item / fps) * 0.45) if fade_dur > 0 else 0.0

    eff_item = f_item / fps
    cycle_path = os.path.join(tmp_dir, "bg_cycle.mp4")
    log(f"Preparing background sequence ({n} items, {eff_item:.2f}s each)...")

    in_cmd = []
    fg = []
    seg_labels = []
    for i, path in enumerate(bg_files):
        if is_image(path):
            in_cmd += ["-loop", "1", "-framerate", str(fps), "-t", f"{eff_item + 0.5:.3f}", "-i", path]
        else:
            in_cmd += ["-stream_loop", "-1", "-i", path]
        fg.append(f"[{i}:v]fps={fps},trim=start_frame=0:end_frame={f_item},setpts=PTS-STARTPTS[r{i}]")
        fg.append(crop_filter_chain(crop_mode, W, H, f"r{i}", f"c{i}"))
        ops = [f"settb=1/{fps}", "format=yuv420p", "setsar=1"] + list(post)
        if fade_mode == "multiple" and eff_fd > 0:
            ops.append(f"fade=t=in:st=0:d={eff_fd:.3f}")
            ops.append(f"fade=t=out:st={max(0.0, eff_item - eff_fd):.3f}:d={eff_fd:.3f}")
        fg.append(f"[c{i}]{','.join(ops)}[s{i}]")
        seg_labels.append(f"[s{i}]")

    if use_xfade:
        prev = "s0"
        for k in range(1, n):
            nxt = f"s{k}"
            out_lbl = f"x{k}"
            off = (k * f_step) / fps
            fg.append(f"[{prev}][{nxt}]xfade=transition=fade:duration={eff_fd:.6f}:offset={off:.6f},settb=1/{fps},format=yuv420p,setsar=1[{out_lbl}]")
            prev = out_lbl
        f_total = n * f_step
        fg.append(f"[{prev}]split=3[rh][rb][rt]")
        fg.append(f"[rh]trim=start_frame=0:end_frame={f_fade},setpts=PTS-STARTPTS,settb=1/{fps}[head]")
        fg.append(f"[rb]trim=start_frame={f_fade}:end_frame={f_total},setpts=PTS-STARTPTS,settb=1/{fps}[body]")
        fg.append(f"[rt]trim=start_frame={f_total}:end_frame={f_total + f_fade},setpts=PTS-STARTPTS,settb=1/{fps}[tail]")
        fg.append(f"[tail][head]xfade=transition=fade:duration={eff_fd:.6f}:offset=0,settb=1/{fps},format=yuv420p,setsar=1[seam]")
        fg.append("[body][seam]concat=n=2:v=1:a=0,format=yuv420p[outv]")
    else:
        fg.append(f"{''.join(seg_labels)}concat=n={n}:v=1:a=0,format=yuv420p[outv]")

    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        *in_cmd,
        "-filter_complex", ";".join(fg),
        "-map", "[outv]", "-an", "-r", str(fps),
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "14", "-pix_fmt", "yuv420p",
        cycle_path,
    ]
    run_ffmpeg_wait(cmd, cancel=cancel)

    in_args = ["-stream_loop", "-1", "-i", cycle_path]
    end_ops = [f"fps={fps}", f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS"]
    if bg_fade_in or bg_fade_out:
        _append_bg_global_fades(end_ops, dur, fade_dur, bg_fade_in, bg_fade_out)
    elif fade_mode in ("single", "crossfade") and fade_dur > 0:
        fd = min(fade_dur, dur)
        end_ops.append(f"fade=t=in:st=0:d={fd:.3f}")
    end_ops.append("format=yuv420p")
    f_chain = [f"[1:v]{','.join(end_ops)}[bg]"]
    return in_args, f_chain


def make_video(job, log=print, progress=lambda n, total: None, cancel=None):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found. Run run.bat (auto-installs) or place ffmpeg.exe in the application folder.")
    if not os.path.isfile(job["audio"]):
        raise RuntimeError("Audio file not found.")

    bg_files = [p for p in (job.get("bg_files") or []) if p]
    for p in bg_files:
        if not os.path.isfile(p):
            raise RuntimeError(f"Background file not found: {p}")
        if not is_media(p):
            raise RuntimeError(f"Unsupported background file format: {p}")
    has_bg = len(bg_files) > 0

    job["out"] = normalize_out_path(job["out"], job["audio"])
    out_dir = os.path.dirname(os.path.abspath(job["out"]))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    lines, prefixes = parse_lyrics_info(job["lyrics"])
    if not lines:
        raise RuntimeError("Lyrics are empty or LRC format could not be parsed. Make sure timestamps like [00:12.50] are present.")
    if job["censor"]:
        apply_censor(lines)
    nk = sum(1 for l in lines if l["kind"] == "karaoke")
    pinfo = f" | stripped prefixes: {', '.join(prefixes)}" if prefixes else ""
    log(f"{len(lines)} lyric lines ({nk} karaoke, {len(lines) - nk} plain){pinfo}")

    W, H = job["size"]
    fs = job["font_size"] or round(min(W, H) * 0.074)
    font_path = find_font(job.get("font_path", ""))
    font_style = (job.get("font_style") or "").strip()
    if font_style:
        var_styles, is_vf = inspect_font_variations(font_path)
        if not var_styles:
            reason = "variable font has no named styles" if is_vf else "font is not a variable font"
            log(f"Note: {reason}; ignoring font style '{font_style}'.")
            font_style = ""

    style = job.get("style") or "apple"
    outline_px = max(0, int(round(job.get("outline_px") or 0))) if has_bg else 0
    outline_color = job.get("outline_color") or "auto"

    fps = job["fps"]
    total = audio_duration(ffmpeg, job["audio"])
    t0 = max(0.0, job.get("t0") or 0.0)
    t1 = job.get("t1") or total
    if job.get("tail") is not None:
        t1 = lines[-1]["end"] + job["tail"]
    t1 = min(t1, total)
    if t1 <= t0:
        raise RuntimeError("End time must be greater than start time.")
    dur = t1 - t0
    f0, f1 = int(t0 * fps), int(t1 * fps)
    nframes = f1 - f0

    vf_info = f", font style '{font_style}'" if font_style else ""
    log(f"Preparing layout ({W}x{H}, font {fs}px{vf_info}, style {style})...")
    r = Renderer(
        lines,
        W,
        H,
        font_path,
        fs,
        dark=job["dark"],
        style=style,
        alpha_only=has_bg,
        outline_px=outline_px,
        outline_color=outline_color,
        t_end=t1,
        font_style=font_style,
    )
    log(f"Rendering {fmt_time(t0)} - {fmt_time(t1)} ({nframes} frames, {fps} fps)")

    fade = job.get("fade") or 0.0
    lyric_fade_in = max(0.0, float(job.get("lyric_fade_in") or 0.0))
    lyric_fade_out = max(0.0, float(job.get("lyric_fade_out") or 0.0))
    pipe_fmt = "rgba" if r.use_rgba else "gray"

    with tempfile.TemporaryDirectory(prefix="pas_") as tmp_dir:
        cmd = [
            ffmpeg, "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", pipe_fmt, "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
        ]
        if has_bg:
            bg_in, bg_fc = prepare_background(ffmpeg, bg_files, W, H, fps, dur, job, tmp_dir, log=log, cancel=cancel)
            cmd += bg_in
            cmd += ["-ss", f"{t0:.3f}", "-t", f"{dur:.3f}", "-i", job["audio"]]
            l_fades = []
            if lyric_fade_in > 0:
                l_fades.append(f"fade=t=in:st=0:d={min(lyric_fade_in, dur):.3f}:alpha=1")
            if lyric_fade_out > 0:
                l_fades.append(f"fade=t=out:st={max(0.0, dur - lyric_fade_out):.3f}:d={min(lyric_fade_out, dur):.3f}:alpha=1")
            l_fade_str = ("," + ",".join(l_fades)) if l_fades else ""
            if r.use_rgba:
                bg_fc.append(f"[0:v]format=rgba{l_fade_str}[lrgba]")
                bg_fc.append("[bg][lrgba]overlay=0:0:shortest=1:format=auto[vout]")
            else:
                fg_col = "white" if job["dark"] else "black"
                bg_fc.append(f"color=c={fg_col}:s={W}x{H}:r={fps}:d={dur + 0.5:.3f},format=rgba[fgcol]")
                bg_fc.append("[0:v]format=gray[lmask]")
                bg_fc.append(f"[fgcol][lmask]alphamerge{l_fade_str}[lrgba]")
                bg_fc.append("[bg][lrgba]overlay=0:0:shortest=1:format=auto[vout]")
            cmd += ["-filter_complex", ";".join(bg_fc), "-map", "[vout]", "-map", "2:a"]
        else:
            cmd += ["-ss", f"{t0:.3f}", "-t", f"{dur:.3f}", "-i", job["audio"], "-map", "0:v", "-map", "1:a"]
            l_fades = []
            bg_col = "black" if job["dark"] else "white"
            if lyric_fade_in > 0:
                l_fades.append(f"fade=t=in:st=0:d={min(lyric_fade_in, dur):.3f}:color={bg_col}")
            if lyric_fade_out > 0:
                l_fades.append(f"fade=t=out:st={max(0.0, dur - lyric_fade_out):.3f}:d={min(lyric_fade_out, dur):.3f}:color={bg_col}")
            if l_fades:
                cmd += ["-vf", ",".join(l_fades)]

        if fade > 0:
            cmd += ["-af", f"afade=t=out:st={max(0.0, dur - fade):.3f}:d={fade:.3f}"]
        cmd += [
            "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", "-shortest", job["out"],
        ]

        ff = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
        err_buf = []
        threading.Thread(target=lambda: err_buf.append(ff.stderr.read()), daemon=True).start()

        try:
            for n, fi in enumerate(range(f0, f1)):
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                ff.stdin.write(r.frame(fi / fps))
                if n % 10 == 0:
                    progress(n + 1, nframes)
            ff.stdin.close()
            ff.wait()
        except Cancelled:
            try:
                ff.stdin.close()
            except Exception:
                pass
            ff.kill()
            ff.wait()
            try:
                os.remove(job["out"])
            except OSError:
                pass
            raise
        except (BrokenPipeError, OSError):
            ff.wait()
            msg = b"".join(err_buf).decode("utf-8", "replace").strip()
            raise RuntimeError("ffmpeg stopped unexpectedly: " + (msg or "no error output"))
        if ff.returncode != 0:
            msg = b"".join(err_buf).decode("utf-8", "replace").strip()
            raise RuntimeError("ffmpeg error: " + msg)

    progress(nframes, nframes)
    return job["out"]


def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter.scrolledtext import ScrolledText

    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    class App:
        def __init__(self, root):
            self.root = root
            root.title(APP_TITLE)
            root.geometry("960x850")
            root.minsize(820, 750)
            self.q = queue.Queue()
            self.cancel = threading.Event()
            self.worker = None
            self.bg_files = []
            self.has_var_font = False
            self._font_cache_key = None

            self.audio_var = tk.StringVar()
            self.out_var = tk.StringVar()
            self.ratio_var = tk.StringVar(value=list(RATIOS)[0])
            self.theme_var = tk.StringVar(value=list(THEMES)[0])
            self.style_var = tk.StringVar(value=list(STYLES)[0])
            self.fps_var = tk.StringVar(value="30")
            self.fs_var = tk.StringVar(value="0")
            self.font_var = tk.StringVar()
            self.font_style_var = tk.StringVar(value="N/A (static font)")
            self.censor_var = tk.BooleanVar(value=False)
            self.tail_on = tk.BooleanVar(value=False)
            self.tail_var = tk.StringVar(value="3")
            self.fade_var = tk.StringVar(value="0")
            self.lyric_fade_in_var = tk.StringVar(value="0")
            self.lyric_fade_out_var = tk.StringVar(value="0")
            self.t0_var = tk.StringVar()
            self.t1_var = tk.StringVar()

            self.bg_item_dur_var = tk.StringVar(value="5")
            self.bg_fade_var = tk.StringVar(value=list(BG_FADES)[1])
            self.bg_fade_dur_var = tk.StringVar(value="0.8")
            self.bg_fade_in_var = tk.BooleanVar(value=False)
            self.bg_fade_out_var = tk.BooleanVar(value=False)
            self.bg_crop_var = tk.StringVar(value=list(BG_CROPS)[0])
            self.bg_dim_var = tk.StringVar(value="0")
            self.bg_blur_var = tk.StringVar(value="0")
            self.outline_px_var = tk.StringVar(value="0")
            self.outline_col_var = tk.StringVar(value=list(OUTLINE_COLORS)[0])

            frm = ttk.Frame(root, padding=12)
            frm.pack(fill="both", expand=True)
            frm.columnconfigure(1, weight=1)

            r = 0
            ttk.Label(frm, text="Music").grid(row=r, column=0, sticky="w")
            ttk.Entry(frm, textvariable=self.audio_var).grid(row=r, column=1, sticky="ew", padx=6)
            ttk.Button(frm, text="Browse...", command=self.pick_audio).grid(row=r, column=2)

            r += 1
            ttk.Label(frm, text="Lyrics: paste karaoke LRC (word-by-word) or plain LRC (line-by-line)").grid(
                row=r, column=0, columnspan=3, sticky="w", pady=(8, 2)
            )
            r += 1
            self.txt = ScrolledText(frm, height=7, wrap="word", undo=True, font=("Consolas", 10))
            self.txt.grid(row=r, column=0, columnspan=3, sticky="nsew")
            frm.rowconfigure(r, weight=1)

            r += 1
            bt = ttk.Frame(frm)
            bt.grid(row=r, column=0, columnspan=3, sticky="w", pady=4)
            ttk.Button(bt, text="Open .lrc file", command=self.open_lrc).pack(side="left")
            ttk.Button(bt, text="Paste from clipboard", command=self.paste_clip).pack(side="left", padx=6)
            ttk.Button(bt, text="Clear", command=lambda: self.txt.delete("1.0", "end")).pack(side="left")
            ttk.Button(bt, text="Check lyrics", command=self.check_lyrics).pack(side="left", padx=6)

            r += 1
            op = ttk.LabelFrame(frm, text="Settings", padding=8)
            op.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(4, 0))
            op.columnconfigure(5, weight=1)

            ttk.Label(op, text="Aspect Ratio").grid(row=0, column=0, sticky="w")
            ttk.Combobox(op, textvariable=self.ratio_var, values=list(RATIOS), state="readonly", width=28).grid(
                row=0, column=1, padx=6, pady=2, sticky="w"
            )
            self.lbl_theme = ttk.Label(op, text="Theme")
            self.lbl_theme.grid(row=0, column=2, sticky="w", padx=(12, 0))
            ttk.Combobox(op, textvariable=self.theme_var, values=list(THEMES), state="readonly", width=20).grid(
                row=0, column=3, padx=6, sticky="w"
            )
            ttk.Label(op, text="FPS").grid(row=0, column=4, sticky="e", padx=(12, 0))
            ttk.Combobox(op, textvariable=self.fps_var, values=["24", "30", "60"], state="readonly", width=5).grid(
                row=0, column=5, padx=6, sticky="w"
            )

            ttk.Label(op, text="Lyric style").grid(row=1, column=0, sticky="w")
            ttk.Combobox(op, textvariable=self.style_var, values=list(STYLES), state="readonly", width=28).grid(
                row=1, column=1, padx=6, pady=2, sticky="w"
            )
            ttk.Label(op, text="Font size (0 = auto)").grid(row=1, column=2, sticky="w", padx=(12, 0))
            ttk.Entry(op, textvariable=self.fs_var, width=8).grid(row=1, column=3, padx=6, sticky="w")

            ttk.Label(op, text="Font").grid(row=2, column=0, sticky="w")
            ttk.Entry(op, textvariable=self.font_var).grid(row=2, column=1, columnspan=4, padx=6, pady=2, sticky="ew")
            ttk.Button(op, text="Browse...", command=self.pick_font).grid(row=2, column=5, sticky="w")

            self.lbl_font_style = ttk.Label(op, text="Font style")
            self.lbl_font_style.grid(row=3, column=0, sticky="w")
            self.cb_font_style = ttk.Combobox(
                op, textvariable=self.font_style_var, values=[], state="disabled", width=28
            )
            self.cb_font_style.grid(row=3, column=1, padx=6, pady=2, sticky="w")
            self.lbl_font_hint = ttk.Label(op, text="")
            self.lbl_font_hint.grid(row=3, column=2, columnspan=4, padx=(12, 0), sticky="w")

            ttk.Checkbutton(op, text="Censor profanity (f*ck, a**)", variable=self.censor_var).grid(
                row=4, column=0, columnspan=2, sticky="w", pady=2
            )
            tf = ttk.Frame(op)
            tf.grid(row=4, column=2, columnspan=4, sticky="w", padx=(12, 0))
            ttk.Checkbutton(tf, text="Stop", variable=self.tail_on).pack(side="left")
            ttk.Entry(tf, textvariable=self.tail_var, width=5).pack(side="left", padx=4)
            ttk.Label(tf, text="seconds after last line").pack(side="left")

            ttk.Label(op, text="Audio fade-out (sec)").grid(row=5, column=0, sticky="w")
            ttk.Entry(op, textvariable=self.fade_var, width=8).grid(row=5, column=1, padx=6, pady=2, sticky="w")
            rf = ttk.Frame(op)
            rf.grid(row=5, column=2, columnspan=4, sticky="w", padx=(12, 0))
            ttk.Label(rf, text="Render from sec").pack(side="left")
            ttk.Entry(rf, textvariable=self.t0_var, width=7).pack(side="left", padx=4)
            ttk.Label(rf, text="to").pack(side="left")
            ttk.Entry(rf, textvariable=self.t1_var, width=7).pack(side="left", padx=4)
            ttk.Label(rf, text="(blank = full)").pack(side="left")

            lf = ttk.Frame(op)
            lf.grid(row=6, column=0, columnspan=6, sticky="w", pady=(2, 0))
            ttk.Label(lf, text="Lyric fade in (sec)").pack(side="left")
            ttk.Entry(lf, textvariable=self.lyric_fade_in_var, width=7).pack(side="left", padx=(6, 16))
            ttk.Label(lf, text="Lyric fade out (sec)").pack(side="left")
            ttk.Entry(lf, textvariable=self.lyric_fade_out_var, width=7).pack(side="left", padx=(6, 0))

            r += 1
            bgf = ttk.LabelFrame(frm, text="Custom Background (optional; Theme controls text color only when media is added)", padding=8)
            bgf.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(8, 0))
            bgf.columnconfigure(0, weight=1)

            top_bg = ttk.Frame(bgf)
            top_bg.grid(row=0, column=0, sticky="ew")
            top_bg.columnconfigure(0, weight=1)

            self.bg_listbox = tk.Listbox(top_bg, height=3, selectmode="extended", activestyle="none")
            self.bg_listbox.grid(row=0, column=0, sticky="ew")
            bg_sb = ttk.Scrollbar(top_bg, orient="vertical", command=self.bg_listbox.yview)
            bg_sb.grid(row=0, column=1, sticky="ns")
            self.bg_listbox.configure(yscrollcommand=bg_sb.set)

            bg_btns = ttk.Frame(top_bg)
            bg_btns.grid(row=0, column=2, padx=(8, 0), sticky="ns")
            ttk.Button(bg_btns, text="Add media...", width=12, command=self.add_bg_media).grid(row=0, column=0, padx=2, pady=1)
            self.btn_bg_rm = ttk.Button(bg_btns, text="Remove", width=12, command=self.remove_bg_media)
            self.btn_bg_rm.grid(row=0, column=1, padx=2, pady=1)
            self.btn_bg_up = ttk.Button(bg_btns, text="Move Up", width=12, command=lambda: self.move_bg_media(-1))
            self.btn_bg_up.grid(row=1, column=0, padx=2, pady=1)
            self.btn_bg_dn = ttk.Button(bg_btns, text="Move Down", width=12, command=lambda: self.move_bg_media(1))
            self.btn_bg_dn.grid(row=1, column=1, padx=2, pady=1)
            self.btn_bg_clr = ttk.Button(bg_btns, text="Clear all", width=25, command=self.clear_bg_media)
            self.btn_bg_clr.grid(row=2, column=0, columnspan=2, padx=2, pady=1, sticky="ew")

            bg_opts1 = ttk.Frame(bgf)
            bg_opts1.grid(row=1, column=0, sticky="w", pady=(6, 2))
            ttk.Label(bg_opts1, text="Sec / item").pack(side="left")
            self.ent_bg_item = ttk.Entry(bg_opts1, textvariable=self.bg_item_dur_var, width=6)
            self.ent_bg_item.pack(side="left", padx=(4, 12))
            ttk.Label(bg_opts1, text="Fade").pack(side="left")
            self.cb_bg_fade = ttk.Combobox(bg_opts1, textvariable=self.bg_fade_var, values=list(BG_FADES), state="readonly", width=22)
            self.cb_bg_fade.pack(side="left", padx=(4, 12))
            self.cb_bg_fade.bind("<<ComboboxSelected>>", lambda e: self._refresh_bg_state())
            ttk.Label(bg_opts1, text="Fade (sec)").pack(side="left")
            self.ent_bg_fade_dur = ttk.Entry(bg_opts1, textvariable=self.bg_fade_dur_var, width=6)
            self.ent_bg_fade_dur.pack(side="left", padx=(4, 12))
            ttk.Label(bg_opts1, text="Crop").pack(side="left")
            self.cb_bg_crop = ttk.Combobox(bg_opts1, textvariable=self.bg_crop_var, values=list(BG_CROPS), state="readonly", width=16)
            self.cb_bg_crop.pack(side="left", padx=4)

            bg_opts2 = ttk.Frame(bgf)
            bg_opts2.grid(row=2, column=0, sticky="w", pady=(2, 0))
            ttk.Label(bg_opts2, text="Bg dim (%)").pack(side="left")
            self.ent_bg_dim = ttk.Entry(bg_opts2, textvariable=self.bg_dim_var, width=6)
            self.ent_bg_dim.pack(side="left", padx=(4, 12))
            ttk.Label(bg_opts2, text="Bg blur").pack(side="left")
            self.ent_bg_blur = ttk.Entry(bg_opts2, textvariable=self.bg_blur_var, width=6)
            self.ent_bg_blur.pack(side="left", padx=(4, 12))
            ttk.Label(bg_opts2, text="Text outline (px)").pack(side="left")
            self.ent_outline_px = ttk.Entry(bg_opts2, textvariable=self.outline_px_var, width=6)
            self.ent_outline_px.pack(side="left", padx=(4, 12))
            ttk.Label(bg_opts2, text="Outline color").pack(side="left")
            self.cb_outline_col = ttk.Combobox(bg_opts2, textvariable=self.outline_col_var, values=list(OUTLINE_COLORS), state="readonly", width=16)
            self.cb_outline_col.pack(side="left", padx=4)

            bg_opts3 = ttk.Frame(bgf)
            bg_opts3.grid(row=3, column=0, sticky="w", pady=(4, 0))
            self.chk_bg_fade_in = ttk.Checkbutton(
                bg_opts3, text="Background fade in", variable=self.bg_fade_in_var, command=self._refresh_bg_state
            )
            self.chk_bg_fade_in.pack(side="left", padx=(0, 16))
            self.chk_bg_fade_out = ttk.Checkbutton(
                bg_opts3, text="Background fade out", variable=self.bg_fade_out_var, command=self._refresh_bg_state
            )
            self.chk_bg_fade_out.pack(side="left")

            r += 1
            ttk.Label(frm, text="Save to").grid(row=r, column=0, sticky="w", pady=(8, 0))
            ttk.Entry(frm, textvariable=self.out_var).grid(row=r, column=1, sticky="ew", padx=6, pady=(8, 0))
            ttk.Button(frm, text="Save as...", command=self.pick_out).grid(row=r, column=2, pady=(8, 0))

            r += 1
            go = ttk.Frame(frm)
            go.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(8, 4))
            go.columnconfigure(2, weight=1)
            self.btn_go = ttk.Button(go, text="Create Video", command=self.start)
            self.btn_go.grid(row=0, column=0)
            self.btn_cancel = ttk.Button(go, text="Cancel", command=self.cancel.set, state="disabled")
            self.btn_cancel.grid(row=0, column=1, padx=6)
            self.pb = ttk.Progressbar(go, mode="determinate", maximum=100)
            self.pb.grid(row=0, column=2, sticky="ew", padx=(8, 0))

            r += 1
            self.status = ttk.Label(frm, text="Ready.")
            self.status.grid(row=r, column=0, columnspan=3, sticky="w")
            r += 1
            self.logbox = ScrolledText(frm, height=4, state="disabled", font=("Consolas", 9))
            self.logbox.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(4, 0))

            self.font_var.trace_add("write", lambda *_: self._refresh_font_state())
            self._refresh_font_state(force=True)
            self._refresh_bg_state()
            self.root.after(100, self.poll)

        def _refresh_font_state(self, force=False):
            raw_path = self.font_var.get().strip()
            if raw_path:
                resolved = raw_path if os.path.isfile(raw_path) else None
                missing_custom = resolved is None
            else:
                missing_custom = False
                try:
                    resolved = find_font("")
                except RuntimeError:
                    resolved = None

            mtime = None
            if resolved is not None:
                try:
                    mtime = os.path.getmtime(resolved)
                except OSError:
                    mtime = None
            cache_key = (resolved, mtime, missing_custom)
            if not force and cache_key == self._font_cache_key:
                return
            self._font_cache_key = cache_key

            if resolved is None:
                self.has_var_font = False
                self.cb_font_style.configure(values=[], state="disabled")
                self.font_style_var.set("N/A")
                self.lbl_font_style.configure(state="disabled")
                self.lbl_font_hint.configure(
                    text="Font file not found" if missing_custom else "No default font found",
                    state="disabled",
                )
                return

            styles, is_vf = inspect_font_variations(resolved)
            if styles:
                prev = self.font_style_var.get()
                self.has_var_font = True
                self.cb_font_style.configure(values=styles, state="readonly")
                if prev not in styles:
                    self.font_style_var.set(pick_default_variation(styles))
                self.lbl_font_style.configure(state="normal")
                self.lbl_font_hint.configure(
                    text=f"Variable font ({len(styles)} styles)",
                    state="normal",
                )
            else:
                self.has_var_font = False
                self.cb_font_style.configure(values=[], state="disabled")
                self.font_style_var.set("No named styles" if is_vf else "N/A (static font)")
                self.lbl_font_style.configure(state="disabled")
                self.lbl_font_hint.configure(
                    text="Variable font (no named styles)" if is_vf else "Static font",
                    state="disabled",
                )

        def _refresh_bg_state(self):
            has_bg = len(self.bg_files) > 0
            multi = len(self.bg_files) > 1
            fade_on = BG_FADES[self.bg_fade_var.get()] != "none" or self.bg_fade_in_var.get() or self.bg_fade_out_var.get()
            self.lbl_theme.configure(text="Text color" if has_bg else "Theme")
            st = "normal" if has_bg else "disabled"
            st_cb = "readonly" if has_bg else "disabled"
            for w in (
                self.btn_bg_rm,
                self.btn_bg_up,
                self.btn_bg_dn,
                self.btn_bg_clr,
                self.ent_bg_dim,
                self.ent_bg_blur,
                self.ent_outline_px,
                self.chk_bg_fade_in,
                self.chk_bg_fade_out,
            ):
                w.configure(state=st)
            self.ent_bg_item.configure(state="normal" if multi else "disabled")
            self.ent_bg_fade_dur.configure(state="normal" if (has_bg and fade_on) else "disabled")
            for cb in (self.cb_bg_fade, self.cb_bg_crop, self.cb_outline_col):
                cb.configure(state=st_cb)

        def _sync_bg_listbox(self, select=None):
            self.bg_listbox.delete(0, "end")
            for p in self.bg_files:
                tag = "[IMG]" if is_image(p) else "[VID]"
                self.bg_listbox.insert("end", f"{tag} {os.path.basename(p)}")
            if select:
                for i in select:
                    if 0 <= i < len(self.bg_files):
                        self.bg_listbox.selection_set(i)
            self._refresh_bg_state()

        def add_bg_media(self):
            paths = filedialog.askopenfilenames(
                title="Select background photos or videos",
                filetypes=[
                    ("Images & Videos", "*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff *.mp4 *.mov *.mkv *.webm *.avi *.m4v *.wmv *.flv *.gif"),
                    ("Images", "*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff"),
                    ("Videos", "*.mp4 *.mov *.mkv *.webm *.avi *.m4v *.wmv *.flv *.gif"),
                    ("All files", "*.*"),
                ],
            )
            if not paths:
                return
            for p in paths:
                if is_media(p):
                    self.bg_files.append(p)
            self._sync_bg_listbox()

        def remove_bg_media(self):
            sel = list(self.bg_listbox.curselection())
            if not sel:
                return
            for i in reversed(sel):
                del self.bg_files[i]
            self._sync_bg_listbox()

        def move_bg_media(self, delta):
            sel = list(self.bg_listbox.curselection())
            if len(sel) != 1:
                return
            i = sel[0]
            j = i + delta
            if not (0 <= j < len(self.bg_files)):
                return
            self.bg_files[i], self.bg_files[j] = self.bg_files[j], self.bg_files[i]
            self._sync_bg_listbox(select=[j])

        def clear_bg_media(self):
            self.bg_files.clear()
            self._sync_bg_listbox()

        def log(self, msg):
            self.logbox.configure(state="normal")
            self.logbox.insert("end", msg + "\n")
            self.logbox.see("end")
            self.logbox.configure(state="disabled")

        def pick_audio(self):
            p = filedialog.askopenfilename(
                title="Select music",
                filetypes=[("Audio", "*.flac *.mp3 *.wav *.m4a *.aac *.ogg *.opus *.wma"), ("All files", "*.*")],
            )
            if p:
                self.audio_var.set(p)
                if not self.out_var.get():
                    self.out_var.set(os.path.splitext(p)[0] + "_lyric_video.mp4")

        def pick_font(self):
            p = filedialog.askopenfilename(
                title="Select font",
                filetypes=[("Font", "*.ttf *.otf"), ("All files", "*.*")],
            )
            if p:
                self.font_var.set(p)
                self._refresh_font_state(force=True)

        def pick_out(self):
            p = filedialog.asksaveasfilename(
                title="Save video",
                defaultextension=".mp4",
                filetypes=[("MP4", "*.mp4")],
                initialfile=os.path.basename(self.out_var.get() or "lyric_video.mp4"),
            )
            if p:
                self.out_var.set(p)

        def open_lrc(self):
            p = filedialog.askopenfilename(
                title="Open LRC",
                filetypes=[("LRC / text", "*.lrc *.txt"), ("All files", "*.*")],
            )
            if not p:
                return
            for enc in ("utf-8-sig", "utf-16", "cp1251", "latin-1"):
                try:
                    data = open(p, encoding=enc).read()
                    break
                except Exception:
                    continue
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", data)

        def paste_clip(self):
            try:
                data = self.root.clipboard_get()
            except tk.TclError:
                return
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", data)

        def check_lyrics(self):
            lines, prefixes = parse_lyrics_info(self.txt.get("1.0", "end"))
            if not lines:
                self.log("No valid lyric lines found. Check the LRC format.")
                return
            nk = sum(1 for l in lines if l["kind"] == "karaoke")
            pinfo = f" | stripped prefixes: {', '.join(prefixes)}" if prefixes else ""
            self.log(
                f"{len(lines)} lines ({nk} karaoke, {len(lines) - nk} plain), "
                f"{fmt_time(lines[0]['start'])} - {fmt_time(lines[-1]['end'])}{pinfo}"
            )

        @staticmethod
        def num(s, default=None, name="number"):
            s = s.strip().replace(",", ".")
            if not s:
                return default
            try:
                return float(s)
            except ValueError:
                raise ValueError(f"'{s}' is not a valid number ({name}).")

        def start(self):
            if self.worker and self.worker.is_alive():
                return
            try:
                audio = self.audio_var.get().strip()
                if not audio:
                    raise ValueError("Please select a music file first.")
                lyrics = self.txt.get("1.0", "end")
                if not lyrics.strip():
                    raise ValueError("Lyrics cannot be empty.")
                out = normalize_out_path(self.out_var.get(), audio)
                self.out_var.set(out)
                self._refresh_font_state()
                job = {
                    "audio": audio,
                    "lyrics": lyrics,
                    "out": out,
                    "size": RATIOS[self.ratio_var.get()],
                    "dark": THEMES[self.theme_var.get()],
                    "style": STYLES[self.style_var.get()],
                    "fps": int(self.fps_var.get()),
                    "font_size": int(self.num(self.fs_var.get(), 0, "font size")),
                    "font_path": self.font_var.get().strip(),
                    "font_style": self.font_style_var.get() if self.has_var_font else "",
                    "censor": self.censor_var.get(),
                    "tail": self.num(self.tail_var.get(), 3.0, "stop delay") if self.tail_on.get() else None,
                    "fade": self.num(self.fade_var.get(), 0.0, "fade-out"),
                    "lyric_fade_in": self.num(self.lyric_fade_in_var.get(), 0.0, "lyric fade-in"),
                    "lyric_fade_out": self.num(self.lyric_fade_out_var.get(), 0.0, "lyric fade-out"),
                    "t0": self.num(self.t0_var.get(), None, "start time"),
                    "t1": self.num(self.t1_var.get(), None, "end time"),
                    "bg_files": list(self.bg_files),
                    "bg_item_dur": self.num(self.bg_item_dur_var.get(), 5.0, "seconds per item"),
                    "bg_fade_mode": BG_FADES[self.bg_fade_var.get()],
                    "bg_fade_dur": self.num(self.bg_fade_dur_var.get(), 0.8, "background fade duration"),
                    "bg_fade_in": self.bg_fade_in_var.get(),
                    "bg_fade_out": self.bg_fade_out_var.get(),
                    "bg_crop": BG_CROPS[self.bg_crop_var.get()],
                    "bg_dim": self.num(self.bg_dim_var.get(), 0.0, "background dim"),
                    "bg_blur": self.num(self.bg_blur_var.get(), 0.0, "background blur"),
                    "outline_px": int(round(self.num(self.outline_px_var.get(), 0.0, "text outline"))),
                    "outline_color": OUTLINE_COLORS[self.outline_col_var.get()],
                }
            except ValueError as e:
                messagebox.showwarning(APP_TITLE, str(e))
                return

            self.cancel.clear()
            self.btn_go.configure(state="disabled")
            self.btn_cancel.configure(state="normal")
            self.pb["value"] = 0
            self.status.configure(text="Processing...")
            self.worker = threading.Thread(target=self._work, args=(job,), daemon=True)
            self.worker.start()

        def _work(self, job):
            try:
                make_video(
                    job,
                    log=lambda m: self.q.put(("log", m)),
                    progress=lambda n, t: self.q.put(("prog", n, t)),
                    cancel=self.cancel,
                )
                self.q.put(("done", job["out"]))
            except Cancelled:
                self.q.put(("cancelled",))
            except Exception as e:
                self.q.put(("error", str(e)))

        def poll(self):
            try:
                while True:
                    m = self.q.get_nowait()
                    kind = m[0]
                    if kind == "log":
                        self.log(m[1])
                    elif kind == "prog":
                        self.pb["value"] = 100.0 * m[1] / max(1, m[2])
                        self.status.configure(text=f"Rendering frame {m[1]}/{m[2]}")
                    elif kind in ("done", "cancelled", "error"):
                        self.btn_go.configure(state="normal")
                        self.btn_cancel.configure(state="disabled")
                        if kind == "done":
                            self.pb["value"] = 100
                            self.status.configure(text="Done: " + m[1])
                            self.log("Done: " + m[1])
                            if messagebox.askyesno(APP_TITLE, "Video created!\n\n" + m[1] + "\n\nOpen output folder?"):
                                if hasattr(os, "startfile"):
                                    os.startfile(os.path.dirname(os.path.abspath(m[1])))
                        elif kind == "cancelled":
                            self.status.configure(text="Cancelled.")
                            self.log("Cancelled.")
                        else:
                            self.status.configure(text="Failed.")
                            self.log("ERROR: " + m[1])
                            messagebox.showerror(APP_TITLE, m[1])
            except queue.Empty:
                pass
            self.root.after(100, self.poll)

    root = tk.Tk()
    ico_path = resource_path("icon.ico")
    if os.path.isfile(ico_path):
        try:
            root.iconbitmap(ico_path)
        except Exception:
            pass
    try:
        ttk.Style().theme_use("vista" if sys.platform.startswith("win") else "clam")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


def run_cli(argv):
    ap = argparse.ArgumentParser(prog="pasteandsing.py --cli")
    ap.add_argument("audio")
    ap.add_argument("lrc")
    ap.add_argument("out")
    ap.add_argument("--ratio", choices=["1:1", "9:16", "16:9"], default="1:1")
    ap.add_argument("--dark", action="store_true")
    ap.add_argument("--style", choices=["apple", "single_fade", "single_karaoke"], default="apple")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--font-size", type=int, default=0)
    ap.add_argument("--font", default="")
    ap.add_argument("--font-style", default="", help="Named style for variable fonts (e.g. 'Bold', 'ExtraLight Italic')")
    ap.add_argument("--censor", action="store_true")
    ap.add_argument("--tail", type=float, default=None)
    ap.add_argument("--fade", type=float, default=0.0)
    ap.add_argument("--lyric-fade-in", type=float, default=0.0)
    ap.add_argument("--lyric-fade-out", type=float, default=0.0)
    ap.add_argument("--t0", type=float, default=None)
    ap.add_argument("--t1", type=float, default=None)
    ap.add_argument("--bg", action="append", default=[])
    ap.add_argument("--bg-duration", type=float, default=5.0)
    ap.add_argument("--bg-fade", choices=["none", "single", "multiple", "crossfade"], default="single")
    ap.add_argument("--bg-fade-dur", type=float, default=0.8)
    ap.add_argument("--bg-fade-in", action="store_true")
    ap.add_argument("--bg-fade-out", action="store_true")
    ap.add_argument("--bg-crop", choices=["full_center", "full_top", "full_bottom", "fit", "fit_blur", "stretch"], default="full_center")
    ap.add_argument("--bg-dim", type=float, default=0.0)
    ap.add_argument("--bg-blur", type=float, default=0.0)
    ap.add_argument("--outline", type=int, default=0)
    ap.add_argument("--outline-color", choices=["auto", "black", "white"], default="auto")
    a = ap.parse_args(argv)
    size = {"1:1": (1080, 1080), "9:16": (1080, 1920), "16:9": (1920, 1080)}[a.ratio]
    text = open(a.lrc, encoding="utf-8-sig").read()
    job = {
        "audio": a.audio,
        "lyrics": text,
        "out": a.out,
        "size": size,
        "dark": a.dark,
        "style": a.style,
        "fps": a.fps,
        "font_size": a.font_size,
        "font_path": a.font,
        "font_style": a.font_style,
        "censor": a.censor,
        "tail": a.tail,
        "fade": a.fade,
        "lyric_fade_in": a.lyric_fade_in,
        "lyric_fade_out": a.lyric_fade_out,
        "t0": a.t0,
        "t1": a.t1,
        "bg_files": a.bg,
        "bg_item_dur": a.bg_duration,
        "bg_fade_mode": a.bg_fade,
        "bg_fade_dur": a.bg_fade_dur,
        "bg_fade_in": a.bg_fade_in,
        "bg_fade_out": a.bg_fade_out,
        "bg_crop": a.bg_crop,
        "bg_dim": a.bg_dim,
        "bg_blur": a.bg_blur,
        "outline_px": a.outline,
        "outline_color": a.outline_color,
    }
    last = [-1]

    def prog(n, t):
        pct = int(100 * n / max(1, t))
        if pct // 10 != last[0]:
            last[0] = pct // 10
            print(f"  {pct}%", flush=True)

    make_video(job, log=print, progress=prog)
    print("done:", a.out)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":
        run_cli(sys.argv[2:])
    else:
        run_gui()