<img width="1280" height="320" alt="PAS Banner (Cooler)" src="https://github.com/user-attachments/assets/5e7cb15d-2e6e-4473-89d9-3470196057c4" />

# PasteAndSing

A desktop tool to create lyric videos, inspired by **Apple Music Sing**. It shows word-by-word highlights, scrolling of lyrics and a progressive blur on lines that are not active.

## Demo

### 1. Square (`1:1` with custom font) — Enhanced Karaoke LRC
*Track: "I'll Do It" — Heidi Montag*

[https://github.com/user-attachments/assets/2a38e245-6a1f-48af-b548-0f1c7c563066](https://github.com/user-attachments/assets/2a38e245-6a1f-48af-b548-0f1c7c563066)

### 2. Portrait (`9:16`) — Enhanced Karaoke LRC
*Track: "Flower in a Hurricane" — Justice (feat. Tame Impala, SZA & King Gizzard & The Lizard Wizard)*

[https://github.com/user-attachments/assets/7d22a85b-b894-45b9-9d90-067a8a91ea64](https://github.com/user-attachments/assets/7d22a85b-b894-45b9-9d90-067a8a91ea64)

### 3. Landscape (`16:9`, 60 FPS) — Plain LRC (Auto Word-Split)
*Track: "GENIE" — JOSEPH*

[https://github.com/user-attachments/assets/f3300a23-b653-4504-aaa0-9110bd1b1c41](https://github.com/user-attachments/assets/f3300a23-b653-4504-aaa0-9110bd1b1c41)

### 4. Landscape (`16:9`, 60 FPS) — Single Line (word fade-in) with Custom Background (5s/item) and Crossfade transition
*Track: "I Really Want to Stay at Your House" - Rosa Walton*
(For all the Cyberpunk: Edgerunners fellas, be careful with this demo👀)

https://github.com/user-attachments/assets/d2110b3a-e354-42c3-bf9d-db46255ba408

### 5. Landscape (`16:9`, 60 FPS) — Single Line (word fade-in) with Custom Background (3.5s/item), Crossfade transition, Bg dim 2%, Bg blur 12, Text Outline (px) 3
*Track: "IGNITE X ALONE PT II" - UNKNOWN (I can't find the original artist that make the remix)*

https://github.com/user-attachments/assets/01d2e864-682a-4489-a554-64218600fd40

## Quick Start (Windows)

1. Get `PasteAndSing.exe` from the [**Releases**](../../releases) page.
2. Click `PasteAndSing.exe`. It works as an app—no Python or FFmpeg needed.

> [!NOTE]
> **Are words missing spaces or timing off?**
> PasteAndSing follows the spacing and timing exactly as written in your `.lrc` file. If words appear stuck together like `<00:12.50>Only<00:12.90>love` or if the lyrics lag, the problem is in the source LRC file—not in the app. Make sure your `.lrc` file uses spacing and accurate timestamps.

## Recommended Workflow

1. Pick your audio file using **Browse...**
2. Paste your LRC lyrics (or load an `.lrc` file).
3. Click **Check lyrics** to see how many lines you have and check the timing.
4. Set **Render from sec** to `0` and **to** to `20`. Then click **Create Video** to preview how it looks.
5. When satisfied, clear the **to** field and render the whole track.

## Interface & Controls

### UI

<img width="960" height="880" alt="PasteAndSing_crop_2" src="https://github.com/user-attachments/assets/a54c9d99-afc9-4620-b51e-4ef670787d90" />

### Lyrics

- **Music / Browse...**: Choose a file (`.flac`, `.mp3`, `.wav`, `.m4a`, `.aac`, `.ogg`, `.opus`, `.wma`, etc.). If **Save to** is empty, it saves the video as `<song>_lyric_video.mp4` in the same folder.
- **Lyrics Box**: Paste word-by-word Enhanced LRC (`[00:12.50]<00:12.50>word<00:12.90>`) or line-by-line plain LRC (`[00:12.50] line`). You can mix both formats. Leading prefixes like `v1:`, `v2:`, `bg:` and wrapped tags like `[bg:...]` / `[v1:...]` are stripped automatically (case-insensitive), including inline prefixes on plain LRC lines.
- **Open .lrc file**: Load lyrics from an `.lrc` or `.txt` file.
- **Paste from clipboard**: Replace the lyrics with what's in your clipboard.
- **Clear**: Remove all text from the lyrics box.
- **Check lyrics**: Check the LRC format without making a video. It shows total lines, karaoke vs plain, start and end time, and any stripped prefixes in the log.
- **Lyric Fade in/Out**: Added global `Lyric fade in (sec)` and `Lyric fade out (sec)` options in **Settings** that work across all lyric styles (`Apple Style`, `Single Line (word fade-in)`, and `Single Line (karaoke)`). On solid themes, lyrics fade to the background color (`white` for Light, `black` for Dark); on custom backgrounds, only the lyric alpha fades so the background stays visible.

### Settings

- **Aspect Ratio**: Choose `1:1` (1080×1080 square), `9:16` (1080×1920 for Shorts/Reels), or `16:9` (1920×1080 widescreen).
- **Theme**: Pick between **Light (black text)** or **Dark (white text)**. When custom background media is added, this label switches to **Text color** and controls text color only.
- **FPS**: Set the frame rate to `24`, `30`, or `60`. `30` is smooth for videos; `60` makes the video smoother, but takes longer to render and makes the file bigger.
- **Lyric style**: Choose between **Apple Style (scroll + blur)**, **Single Line (word fade-in)**, or **Single Line (karaoke)**. In single-line styles, simultaneous lines are grouped vertically in the center.
- **Font size (0 = auto)**: Leave at `0` for auto sizing or type a number like `70` or `100` to set a custom size.
- **Font / Browse...**: Pick a `.ttf` or `.otf` font. Leave it blank to use the built-in **Inter Bold** font. If characters show as boxes (like with non-Latin scripts), clear this field or pick a font that supports that language.
- **Font style**: Pick a named style when using a variable font. Shows `N/A (static font)` for static fonts or `No named styles` if a variable font defines none, and stays disabled in both cases.
- **Censor profanity**: Hides profanity (like `f*ck`, `a**`, etc.) visually without changing the timing.
- **Stop [N] seconds after last line**: Check this to end the video `N` seconds (default `3`) after the last lyric ends. Unchecked means the video lasts the full length of the audio.
- **Audio fade-out (sec)**: Sets a fade-out at the end of the video (`0` means no fade).
- **Render from sec / to**: Render a part of the track. Leave blank to render the full file.

### Custom Background

- **Add media...**: Optional. Add photos (`.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.tif`, `.tiff`) or videos (`.mp4`, `.mov`, `.mkv`, `.webm`, `.avi`, `.m4v`, `.wmv`, `.flv`, `.gif`) to the background playlist (when media is added, **Theme** switches to **Text color** and controls text color only). Leaving the list empty keeps the other background controls disabled and uses the solid theme background.
- **Remove / Move Up / Move Down / Clear all**: Delete the selected item(s), reorder a selected item in the playlist, or clear all items from the list.
- **Sec / item**: Set how many seconds each item stays on screen (default `5`, minimum `0.5`). Enabled when 2 or more items are added.
- **Fade**: Choose the transition style between background items (`None`, `Single (fade-in once)` [default], `Multiple (fade per item)`, or `Crossfade (smooth blend)`).
- **Fade (sec)**: Set the duration of the fade transition in seconds (default `0.8`). Disabled when **Fade** is set to `None`.
- **Crop**: Choose how media fits the aspect ratio (`Full (Center)` [default], `Full (Top)`, `Full (Bottom)`, `Fit (Letterbox)`, `Fit + Blur Fill`, or `Stretch`).
- **Bg dim (%)**: Darken the background by a percentage (`0–95`, default `0` means no dimming) so lyrics stay readable.
- **Bg blur**: Apply blur to the custom background (`0–40`, default `0` means no blur).
- **Text outline (px)**: Add an outline around the lyrics in pixels (`0` means no outline) for extra contrast. Only active when custom background media is added.
- **Outline color**: Choose the color of the text outline (`Auto (contrast)` [default], `Black`, or `White`).
- **Background Fade in/out**: Added `Background fade in` and `Background fade out` checkboxes inside **Custom Background** (enabled only when media is added), using the duration set in `Fade (sec)`.

### Output & Rendering

- **Save to / Save as...**: Choose where to save the video and what to name it.
- **Create Video / Cancel**: Start the rendering process. Clicking **Cancel** stops it right away and removes the incomplete file.
- **Progress Bar & Log**: Shows how much is done, the status (e.g., `Ready.`, `Processing...`, `Rendering frame X/Y`, `Done:`, `Cancelled.`, `Failed.`), and any errors that happen.

## Performance & Export Time

If it takes a while to export, or you’re stuck at the 'preparing background sequence' stage and all of a sudden your PC’s fans kick in - don’t worry! As the video is rendered frame by frame using CPU based encoding (libx264) then the performance does depend on what you’ve set up:

* The resolution (e.g. `16:9` 1080p) and fps (`60`) means there is much more work to do compared to `1:1` at `30fps`.

* When adding in multiple images/videos and using **Crossfade**, or **Bg blur** / **Fit + Blur Fill**, then FFmpeg does a lot of pre-processing prior to the actual lyric render.

* **Single Line (word fade-in)** does use some form of sub-pixel interpolation to make the words move more smoothly, so this is a little bit more work.

> [!TIP]
> **For fast exports or a quick preview**, lower the fps down to 30, avoid the heavy blurs/crossfades when testing and use **Render from sec … to …** to export a short clip before doing the whole song.

## Tutorial

- Don't know how to use it? [Click here for the video tutorial](https://www.tiktok.com/@mi_rai_1/video/7719524785872538887).

## Run from Source

You need **Python 3.9 or higher**.

```bash
pip install -r requirements.txt
python pasteandsing.py
```

*(On Windows, double-click `run.bat` to install dependencies and open the app. Use `build_exe.bat` to make a standalone `.exe` file.)*

### CLI Mode

```bash
python pasteandsing.py --cli song.flac lyrics.lrc output.mp4 --ratio 9:16 --dark --fps 60
```

Additional flags:
- **Lyric & font:** `--style {apple,single_fade,single_karaoke}`, `--font-size N`, `--font PATH`, `--font-style NAME`, `--censor`
- **Timing & audio:** `--tail SEC`, `--fade SEC`, `--t0 SEC`, `--t1 SEC`
- **Custom background:** `--bg PATH` (repeatable), `--bg-duration SEC`, `--bg-fade {none,single,multiple,crossfade}`, `--bg-fade-dur SEC`, `--bg-crop {full_center,full_top,full_bottom,fit,fit_blur,stretch}`, `--bg-dim 0-95`, `--bg-blur 0-40`, `--outline PX`, `--outline-color {auto,black,white}`

## Assets

- The included font is **Inter Bold** (SIL Open Font License. See `fonts/Inter-LICENSE.txt`).
