<img width="1280" height="320" alt="PAS Banner" src="https://github.com/user-attachments/assets/0f9ead0e-1c81-40c8-aa7d-e7c7884d5f1b" />

# PasteAndSing

A desktop tool to create lyric videos, inspired by **Apple Music Sing**. It shows word-by-word highlights, scrolling of lyrics and a progressive blur on lines that are not active.

## Demo

### 1. Square (`1:1` with custom font) — Enhanced Karaoke LRC
*Track: "I'll Do It" — Heidi Montag*

https://github.com/user-attachments/assets/2a38e245-6a1f-48af-b548-0f1c7c563066

### 2. Portrait (`9:16`) — Enhanced Karaoke LRC
*Track: "Flower in a Hurricane" — Justice (feat. Tame Impala, SZA & King Gizzard & The Lizard Wizard)*

https://github.com/user-attachments/assets/7d22a85b-b894-45b9-9d90-067a8a91ea64

### 3. Landscape (`16:9`, 60 FPS) — Plain LRC (Auto Word-Split)
*Track: "GENIE" — JOSEPH*

https://github.com/user-attachments/assets/f3300a23-b653-4504-aaa0-9110bd1b1c41

## Quick Start (Windows)

1. Get `PasteAndSing.exe` from the [**Releases**](../../releases) page.

2. Click `PasteAndSing.exe`. It works as an app—no Python or FFmpeg needed.

> [!NOTE]

> **Are words missing spaces or timing off?**

> PasteAndSing follows the spacing and timing exactly as written in your `.lrc` file. If words appear stuck together like `<00:12.50>Only<00:12.90>love` or if the lyrics lag, the problem is in the source LRC file—not in the app. Make sure your `.lrc` file uses spacing and accurate timestamps.

## Recommended Workflow

1. Pick your audio file using **Browse...**

2. Paste your LRC lyrics (. Load an `.lrc` file).

3. Click **Check lyrics** to see how lines you have and check the timing.

4. Set **Render from sec** to `0` and **to** to `20`. Then click **Create Video** to preview how it looks.

5. When satisfied, clear the **to** field. Render the whole track.

## Interface & Controls

### UI

<img width="920" height="830" alt="pasteandsing_cropped" src="https://github.com/user-attachments/assets/1c09980f-f3d2-458e-a954-76c9215b4d44" />

### Lyrics

* **Music / Browse...**: Choose a file (`.flac`, `.mp3`, `.wav`, `.m4a`, `.ogg`, etc.). If **Save to** is empty, it saves the video as `<song>_lyric_video.mp4` in the folder.

* **Lyrics Box**: Paste word-by-word Enhanced LRC (`<00:12.50>word<00:12.90>`) or line-by-line plain LRC (`[00:12.50] line`). You can mix both formats.

* **Open.lrc file**: Load lyrics from an `.lrc` or `.txt` file.

* **Paste from clipboard**: Replace the lyrics with whats in your clipboard.

* **Clear**: Remove all text from the lyrics box.

* **Check lyrics**: Check the LRC format without making a video. It shows lines, karaoke vs plain and the start and end time in the log.

### Settings

* **Aspect Ratio**: Choose `1:1` (1080×1080 square), `9:16` (1080×1920 for Stories/Reels) or `16:9` (1920×1080 widescreen).

* **Theme**: Pick between **Light** (light background, black text) or **Dark** (black background, white text).

* **FPS**: Set the frame rate to `24`, `30` or `60`. `30` Is smooth for videos. `60` Makes the video smoother. Takes longer to render and makes the file bigger.

* **Font size**: Leave at `0` for sizing or type a number like `70` or `100` to set a custom size.

* **Font / Browse...**: Pick a `.ttf` or `.otf` font.. Leave it blank to use the built-in **Inter Bold** font. If characters show as boxes (like with -Latin scripts), clear this field or pick a font that supports that language.

* **Censor profanity**: Hides profanity (like `f*ck`, `a**`, etc.) visually without changing the timing.

* **Stop [N] seconds after line**: Check this to end the video `N` seconds after the last lyric appears. Unchecked means the video lasts the length of the audio.

* **Audio fade-out (sec)**: Sets a fade-out at the end of the video (`0` means no fade).

* **Render from sec / to**: Render a part of the track. Leave blank to render the file.

### Output & Rendering

* **Save to / Save as...**: Choose where to save the video and what to name it.

* **Create Video / Cancel**: Start the rendering process. Clicking **Cancel** stops it away and removes the incomplete file.

* **Progress Bar & Log**: Shows how much is done, the status (``) and any errors that happen.

## Tutorial

* Don't know how to use it? [Click here for the video tutorial](https://www.tiktok.com/@mi_rai_1/video/7719524785872538887?is_from_webapp=1&sender_device=pc).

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

## Assets

* The included font is **Inter Bold** (SIL Open Font License. See `fonts/Inter-LICENSE.txt`).
