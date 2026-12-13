#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Lyric Video Maker - Apple Music Sing style (word-by-word highlight, smooth scrolling, blurred inactive lines).

Usage (GUI):   python pasteandsing.py      (or double-click run.bat)
Usage (CLI):   python pasteandsing.py --cli song.flac lyrics.lrc output.mp4 [--censor --tail 3 --fade 1.2]

Supported lyrics:
  - Enhanced LRC (karaoke)  : [00:12.50] <00:12.50>word<00:12.90> <00:13.00>again <00:13.50>
  - Plain LRC (line-by-line): [00:12.50] word again
  Both formats can be mixed. Plain LRC is automatically split per word (weighted by word length).

Requires: Python 3.9+, pillow, numpy, imageio-ffmpeg (or ffmpeg in PATH).
"""
import argparse
import os
import queue
import re
import shutil
import subprocess
import sys
import threading

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

APP_TITLE = "PasteAndSing"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # prevent console window flash on Windows

RATIOS = {
    "1:1  (1080x1080)": (1080, 1080),
    "9:16  (1080x1920, Shorts/Reels)": (1080, 1920),
    "16:9  (1920x1080)": (1920, 1080),
}
THEMES = {
    "Light (black text)": False,
    "Dark (white text)": True,
}


# =====================================================================
#  Utilities
# =====================================================================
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
    cands = [user_path, resource_path(os.path.join("fonts", "Inter-Bold.otf")),
             r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf",
             "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
    for p in cands:
        if p and os.path.isfile(p):
            return p
    raise RuntimeError("Font not found. Place Inter-Bold.otf in the 'fonts' folder or choose a custom font.")


def audio_duration(ffmpeg, path):
    p = subprocess.run([ffmpeg, "-hide_banner", "-i", path], capture_output=True,
                       creationflags=NOWIN)
    err = p.stderr.decode("utf-8", "replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if not m:
        raise RuntimeError("Could not read audio duration. Is the audio file valid?")
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])


def fmt_time(s):
    return f"{int(s // 60)}:{s % 60:05.2f}"


# =====================================================================
#  Lyrics Parser (Enhanced Karaoke LRC + Plain LRC)
# =====================================================================
TAG = re.compile(r"<(\d+):(\d+)(?:[.:](\d+))?>")
STAMP = re.compile(r"\[(\d+):(\d+)(?:[.:](\d+))?\]")
LEAD_STAMPS = re.compile(r"^(?:\s*\[\d+:\d+(?:[.:]\d+)?\])+")


def to_sec(m, s, frac):
    v = int(m) * 60 + int(s)
    if frac:
        v += float("0." + frac)
    return v


def parse_enhanced(body):
    """'<t>word<t> <t>again <t>' -> (words, open_end). words = [[seg,...],...]; seg = {text,start,end}.
    A single 'word' may contain multiple segments (syllables without spaces, e.g., 'mu' + 'sic')."""
    parts = TAG.split(body)
    toks = [(to_sec(parts[i], parts[i + 1], parts[i + 2]), parts[i + 3])
            for i in range(1, len(parts), 4)]
    words, cur = [], []
    open_end = False
    for j, (t, txt) in enumerate(toks):
        if txt == "":
            continue                                   # end-of-line marker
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
    """Plain LRC: distribute line duration across words based on character length."""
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


def parse_lyrics(text):
    entries = []
    for raw in text.splitlines():
        raw = raw.strip().lstrip("\ufeff")
        lead = LEAD_STAMPS.match(raw)
        if not lead:
            continue
        stamps = [to_sec(*m) for m in STAMP.findall(lead.group(0))]
        body = re.sub(r"^\s*v\d+:\s*", "", raw[lead.end():])
        if TAG.search(body):
            words, open_end = parse_enhanced(body)
            if words:
                entries.append({"start": words[0][0]["start"], "words": words,
                                "open_end": open_end, "text": None, "kind": "karaoke"})
        else:
            for s in stamps:
                entries.append({"start": s, "words": None, "text": body.strip(), "kind": "plain"})
    entries.sort(key=lambda e: e["start"])

    lines = []
    for i, e in enumerate(entries):
        nxt = entries[i + 1]["start"] if i + 1 < len(entries) else None
        if e["words"] is not None:
            words = e["words"]
            if e["open_end"]:
                last = words[-1][-1]
                cap = last["start"] + 1.0
                last["end"] = min(cap, nxt) if (nxt is not None and nxt > last["start"]) else cap
        else:
            if not e["text"]:
                continue                               # empty line = pause marker
            words = plain_words(e["text"], e["start"], nxt)
            if not words:
                continue
        lines.append({"start": words[0][0]["start"], "end": words[-1][-1]["end"],
                      "words": words, "kind": e["kind"]})
    return lines


CENSOR = [
    (re.compile(r"fuck", re.I), (1,)),         # f*ck
    (re.compile(r"shit", re.I), (2,)),         # sh*t
    (re.compile(r"bitch", re.I), (1,)),        # b*tch
    (re.compile(r"\bass\b", re.I), (1, 2)),    # a**
    (re.compile(r"dick", re.I), (1,)),         # d*ck
    (re.compile(r"pussy", re.I), (1,)),        # p*ssy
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


# =====================================================================
#  Renderer
# =====================================================================
def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


class Renderer:
    LEAD = 0.35      # start scrolling slightly before the line is sung (seconds)
    TRANS = 0.65     # scroll transition duration (seconds)

    def __init__(self, lines, W, H, font_path, font_size, dark=False):
        self.W, self.H = W, H
        self.fg, self.bg = (1.0, 0.0) if dark else (0.0, 1.0)
        fs = font_size
        s = fs / 80.0
        self.margin = round(W * 0.083)
        self.line_h = round(fs * 1.2)
        self.gap = round(fs * 0.375)
        self.pad = round(fs * 0.375)
        self.anchor = round(H * 0.278)
        self.feather = max(4, round(fs * 0.425))
        self.blur = [0, 3 * s, 5.5 * s, 8 * s]
        self.font = ImageFont.truetype(font_path, fs)
        self.lines = lines
        self.starts = [ln["start"] for ln in lines]
        self._layout()
        self.layout_y = [ln["layout_y"] for ln in lines]

    def _layout(self):
        W, pad, line_h, font = self.W, self.pad, self.line_h, self.font
        maxw = W - 2 * self.margin
        y_cursor = 0
        for ln in self.lines:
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

            h = pad * 2 + len(rows) * line_h
            img = Image.new("L", (W, h), 0)
            d = ImageDraw.Draw(img)
            row_info = []
            for r, widx in enumerate(rows):
                d.text((self.margin, pad + r * line_h), " ".join(wtexts[i] for i in widx),
                       font=font, fill=255)
                y0 = 0 if r == 0 else pad + r * line_h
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
            ln["h"], ln["rows"], ln["img"], ln["lv"] = h, row_info, img, {}
            ln["layout_y"] = y_cursor
            y_cursor += len(rows) * line_h + self.gap

    def _level(self, ln, idx):
        lv = ln["lv"]
        if idx not in lv:
            rad = self.blur[idx]
            im = ln["img"] if rad == 0 else ln["img"].filter(ImageFilter.GaussianBlur(rad))
            lv[idx] = np.asarray(im, dtype=np.uint8)
        return lv[idx]

    def position(self, t):
        p = 0.0
        for k in range(1, len(self.starts)):
            p += ease((t - (self.starts[k] - self.LEAD)) / self.TRANS)
        return p

    def _row_mask(self, t, segs):
        W = self.W
        arr = np.zeros(W, dtype=np.float32)
        F = self.feather
        for x0, x1, s, e in segs:
            p = (t - s) / (e - s)
            if p <= 0:
                continue
            a, b = max(0, int(x0)), min(W, int(np.ceil(x1)))
            if b <= a:
                continue
            if p >= 1:
                arr[a:b] = 1.0
                continue
            edge = x0 + p * (x1 - x0 + F)
            xs = np.arange(a, b, dtype=np.float32)
            arr[a:b] = np.maximum(arr[a:b], np.clip((edge - xs) / F, 0, 1))
        return arr

    def frame(self, t):
        W, H, pad = self.W, self.H, self.pad
        pos = self.position(t)
        n = len(self.lines)
        i = min(int(pos), n - 1)
        f = pos - i
        j = min(i + 1, n - 1)
        scroll_y = self.layout_y[i] + f * (self.layout_y[j] - self.layout_y[i])
        last_lv = len(self.blur) - 1

        canvas = np.full((H, W), self.bg, dtype=np.float32)
        for k, ln in enumerate(self.lines):
            dist = abs(pos - k)
            top = int(round(ln["layout_y"] - scroll_y + self.anchor)) - pad
            h = ln["h"]
            if top >= H or top + h <= 0:
                if dist > 6 and ln["lv"]:
                    ln["lv"].clear()
                continue
            ys, ye = max(0, top), min(H, top + h)
            a, b = ys - top, ye - top

            dd = min(dist, last_lv)
            lo = int(dd)
            hi = min(lo + 1, last_lv)
            fr = dd - lo
            cov = self._level(ln, lo)[a:b].astype(np.float32)
            if fr > 0 and hi != lo:
                cov = cov * (1 - fr) + self._level(ln, hi)[a:b].astype(np.float32) * fr
            cov /= 255.0

            dim = 0.32 - 0.06 * min(max(dist - 1, 0), 3)
            wgt = max(0.0, 1.0 - dist)
            if wgt > 0:
                mask = np.zeros((h, W), dtype=np.float32)
                for y0, y1, segs in ln["rows"]:
                    mask[y0:y1, :] = self._row_mask(t, segs)[None, :]
                op = dim + (1 - dim) * wgt * mask[a:b]
            else:
                op = dim
            reg = canvas[ys:ye]
            reg += (self.fg - reg) * (cov * op)
        return (canvas * 255.0 + 0.5).astype(np.uint8).tobytes()


# =====================================================================
#  Render Pipeline -> mp4
# =====================================================================
class Cancelled(Exception):
    pass


def make_video(job, log=print, progress=lambda n, total: None, cancel=None):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found. Run run.bat (auto-installs) or place ffmpeg.exe in the application folder.")
    if not os.path.isfile(job["audio"]):
        raise RuntimeError("Audio file not found.")

    job["out"] = normalize_out_path(job["out"], job["audio"])
    out_dir = os.path.dirname(os.path.abspath(job["out"]))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    lines = parse_lyrics(job["lyrics"])
    if not lines:
        raise RuntimeError("Lyrics are empty or LRC format could not be parsed. Make sure timestamps like [00:12.50] are present.")
    if job["censor"]:
        apply_censor(lines)
    nk = sum(1 for l in lines if l["kind"] == "karaoke")
    log(f"{len(lines)} lyric lines ({nk} karaoke, {len(lines) - nk} plain)")

    W, H = job["size"]
    fs = job["font_size"] or round(min(W, H) * 0.074)
    font_path = find_font(job.get("font_path", ""))
    log(f"Preparing layout ({W}x{H}, font {fs}px)...")
    r = Renderer(lines, W, H, font_path, fs, dark=job["dark"])

    fps = job["fps"]
    total = audio_duration(ffmpeg, job["audio"])
    t0 = max(0.0, job.get("t0") or 0.0)
    t1 = job.get("t1") or total
    if job.get("tail") is not None:
        t1 = lines[-1]["end"] + job["tail"]
    t1 = min(t1, total)
    if t1 <= t0:
        raise RuntimeError("End time must be greater than start time.")
    f0, f1 = int(t0 * fps), int(t1 * fps)
    nframes = f1 - f0
    log(f"Rendering {fmt_time(t0)} - {fmt_time(t1)} ({nframes} frames, {fps} fps)")

    fade = job.get("fade") or 0.0
    cmd = [ffmpeg, "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
           "-ss", f"{t0:.3f}", "-t", f"{t1 - t0:.3f}", "-i", job["audio"],
           "-map", "0:v", "-map", "1:a"]
    if fade > 0:
        cmd += ["-af", f"afade=t=out:st={max(0.0, t1 - t0 - fade):.3f}:d={fade}"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", "-shortest", job["out"]]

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


# =====================================================================
#  GUI
# =====================================================================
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
            root.geometry("920x800")
            root.minsize(780, 680)
            self.q = queue.Queue()
            self.cancel = threading.Event()
            self.worker = None

            self.audio_var = tk.StringVar()
            self.out_var = tk.StringVar()
            self.ratio_var = tk.StringVar(value=list(RATIOS)[0])
            self.theme_var = tk.StringVar(value=list(THEMES)[0])
            self.fps_var = tk.StringVar(value="30")
            self.fs_var = tk.StringVar(value="0")
            self.font_var = tk.StringVar()
            self.censor_var = tk.BooleanVar(value=False)
            self.tail_on = tk.BooleanVar(value=False)
            self.tail_var = tk.StringVar(value="3")
            self.fade_var = tk.StringVar(value="0")
            self.t0_var = tk.StringVar()
            self.t1_var = tk.StringVar()

            frm = ttk.Frame(root, padding=12)
            frm.pack(fill="both", expand=True)
            frm.columnconfigure(1, weight=1)

            r = 0
            ttk.Label(frm, text="Music").grid(row=r, column=0, sticky="w")
            ttk.Entry(frm, textvariable=self.audio_var).grid(row=r, column=1, sticky="ew", padx=6)
            ttk.Button(frm, text="Browse...", command=self.pick_audio).grid(row=r, column=2)

            r += 1
            ttk.Label(frm, text="Lyrics: paste karaoke LRC (word-by-word) or plain LRC (line-by-line)").grid(
                row=r, column=0, columnspan=3, sticky="w", pady=(12, 2))
            r += 1
            self.txt = ScrolledText(frm, height=14, wrap="word", undo=True, font=("Consolas", 10))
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
            op.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(6, 0))
            op.columnconfigure(5, weight=1)
            ttk.Label(op, text="Aspect Ratio").grid(row=0, column=0, sticky="w")
            ttk.Combobox(op, textvariable=self.ratio_var, values=list(RATIOS), state="readonly",
                         width=30).grid(row=0, column=1, padx=6, pady=2, sticky="w")
            ttk.Label(op, text="Theme").grid(row=0, column=2, sticky="w", padx=(12, 0))
            ttk.Combobox(op, textvariable=self.theme_var, values=list(THEMES), state="readonly",
                         width=20).grid(row=0, column=3, padx=6, sticky="w")
            ttk.Label(op, text="FPS").grid(row=0, column=4, sticky="e", padx=(12, 0))
            ttk.Combobox(op, textvariable=self.fps_var, values=["24", "30", "60"], state="readonly",
                         width=5).grid(row=0, column=5, padx=6, sticky="w")

            ttk.Label(op, text="Font size (0 = auto)").grid(row=1, column=0, sticky="w")
            ttk.Entry(op, textvariable=self.fs_var, width=8).grid(row=1, column=1, padx=6, pady=2, sticky="w")
            ttk.Label(op, text="Font").grid(row=1, column=2, sticky="w", padx=(12, 0))
            ttk.Entry(op, textvariable=self.font_var).grid(row=1, column=3, columnspan=2, padx=6, sticky="ew")
            ttk.Button(op, text="Browse...", command=self.pick_font).grid(row=1, column=5, sticky="w")

            ttk.Checkbutton(op, text="Censor profanity (f*ck, a**)", variable=self.censor_var).grid(
                row=2, column=0, columnspan=2, sticky="w", pady=2)
            tf = ttk.Frame(op)
            tf.grid(row=2, column=2, columnspan=4, sticky="w", padx=(12, 0))
            ttk.Checkbutton(tf, text="Stop", variable=self.tail_on).pack(side="left")
            ttk.Entry(tf, textvariable=self.tail_var, width=5).pack(side="left", padx=4)
            ttk.Label(tf, text="seconds after last line").pack(side="left")

            ttk.Label(op, text="Audio fade-out (sec)").grid(row=3, column=0, sticky="w")
            ttk.Entry(op, textvariable=self.fade_var, width=8).grid(row=3, column=1, padx=6, pady=2, sticky="w")
            rf = ttk.Frame(op)
            rf.grid(row=3, column=2, columnspan=4, sticky="w", padx=(12, 0))
            ttk.Label(rf, text="Render from sec").pack(side="left")
            ttk.Entry(rf, textvariable=self.t0_var, width=7).pack(side="left", padx=4)
            ttk.Label(rf, text="to").pack(side="left")
            ttk.Entry(rf, textvariable=self.t1_var, width=7).pack(side="left", padx=4)
            ttk.Label(rf, text="(blank = full)").pack(side="left")

            r += 1
            ttk.Label(frm, text="Save to").grid(row=r, column=0, sticky="w", pady=(10, 0))
            ttk.Entry(frm, textvariable=self.out_var).grid(row=r, column=1, sticky="ew", padx=6, pady=(10, 0))
            ttk.Button(frm, text="Save as...", command=self.pick_out).grid(row=r, column=2, pady=(10, 0))

            r += 1
            go = ttk.Frame(frm)
            go.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(10, 4))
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
            self.logbox = ScrolledText(frm, height=6, state="disabled", font=("Consolas", 9))
            self.logbox.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(4, 0))

            self.root.after(100, self.poll)

        # ---- helpers
        def log(self, msg):
            self.logbox.configure(state="normal")
            self.logbox.insert("end", msg + "\n")
            self.logbox.see("end")
            self.logbox.configure(state="disabled")

        def pick_audio(self):
            p = filedialog.askopenfilename(title="Select music", filetypes=[
                ("Audio", "*.flac *.mp3 *.wav *.m4a *.aac *.ogg *.opus *.wma"), ("All files", "*.*")])
            if p:
                self.audio_var.set(p)
                if not self.out_var.get():
                    self.out_var.set(os.path.splitext(p)[0] + "_lyric_video.mp4")

        def pick_font(self):
            p = filedialog.askopenfilename(title="Select font", filetypes=[
                ("Font", "*.ttf *.otf"), ("All files", "*.*")])
            if p:
                self.font_var.set(p)

        def pick_out(self):
            p = filedialog.asksaveasfilename(title="Save video", defaultextension=".mp4",
                                             filetypes=[("MP4", "*.mp4")],
                                             initialfile=os.path.basename(self.out_var.get() or "lyric_video.mp4"))
            if p:
                self.out_var.set(p)

        def open_lrc(self):
            p = filedialog.askopenfilename(title="Open LRC", filetypes=[
                ("LRC / text", "*.lrc *.txt"), ("All files", "*.*")])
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
            lines = parse_lyrics(self.txt.get("1.0", "end"))
            if not lines:
                self.log("No valid lyric lines found. Check the LRC format.")
                return
            nk = sum(1 for l in lines if l["kind"] == "karaoke")
            self.log(f"{len(lines)} lines ({nk} karaoke, {len(lines) - nk} plain), "
                     f"{fmt_time(lines[0]['start'])} - {fmt_time(lines[-1]['end'])}")

        @staticmethod
        def num(s, default=None, name="number"):
            s = s.strip().replace(",", ".")
            if not s:
                return default
            try:
                return float(s)
            except ValueError:
                raise ValueError(f"'{s}' is not a valid number ({name}).")

        # ---- run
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
                job = {
                    "audio": audio, "lyrics": lyrics, "out": out,
                    "size": RATIOS[self.ratio_var.get()], "dark": THEMES[self.theme_var.get()],
                    "fps": int(self.fps_var.get()),
                    "font_size": int(self.num(self.fs_var.get(), 0, "font size")),
                    "font_path": self.font_var.get().strip(),
                    "censor": self.censor_var.get(),
                    "tail": self.num(self.tail_var.get(), 3.0, "stop delay") if self.tail_on.get() else None,
                    "fade": self.num(self.fade_var.get(), 0.0, "fade-out"),
                    "t0": self.num(self.t0_var.get(), None, "start time"),
                    "t1": self.num(self.t1_var.get(), None, "end time"),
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
                make_video(job, log=lambda m: self.q.put(("log", m)),
                           progress=lambda n, t: self.q.put(("prog", n, t)), cancel=self.cancel)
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


# =====================================================================
#  Entry point
# =====================================================================
def run_cli(argv):
    ap = argparse.ArgumentParser(prog="pasteandsing.py --cli")
    ap.add_argument("audio")
    ap.add_argument("lrc")
    ap.add_argument("out")
    ap.add_argument("--ratio", choices=["1:1", "9:16", "16:9"], default="1:1")
    ap.add_argument("--dark", action="store_true")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--font-size", type=int, default=0)
    ap.add_argument("--font", default="")
    ap.add_argument("--censor", action="store_true")
    ap.add_argument("--tail", type=float, default=None)
    ap.add_argument("--fade", type=float, default=0.0)
    ap.add_argument("--t0", type=float, default=None)
    ap.add_argument("--t1", type=float, default=None)
    a = ap.parse_args(argv)
    size = {"1:1": (1080, 1080), "9:16": (1080, 1920), "16:9": (1920, 1080)}[a.ratio]
    text = open(a.lrc, encoding="utf-8-sig").read()
    job = {"audio": a.audio, "lyrics": text, "out": a.out, "size": size, "dark": a.dark,
           "fps": a.fps, "font_size": a.font_size, "font_path": a.font, "censor": a.censor,
           "tail": a.tail, "fade": a.fade, "t0": a.t0, "t1": a.t1}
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