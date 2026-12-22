#!/usr/bin/env python3
"""Render an authentic 16-bit pixel-art Brummie Researcher Lab animated GIF (+ MP4) with live CPRD stats."""

import math
import shutil
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

BASE = Path("/Users/simple/teamwork_projects/cprd_protocol_adherence")
OUT_DIR = BASE / "outputs/figures"
TMP = Path("/tmp/pixel_lab_frames")
if TMP.exists():
    shutil.rmtree(TMP)
TMP.mkdir(parents=True, exist_ok=True)

# Logical pixel canvas (crisp 16-bit look) upscaled 3x via NEAREST -> 960x540
LW, LH = 320, 180
SCALE = 3
FPS = 12
TOTAL_FRAMES = 180  # 15 seconds seamless loop

# Colour palette (cosy pixel lab)
WALL_DARK = (24, 32, 52)
WALL_TRIM = (42, 56, 86)
FLOOR_A = (46, 56, 74)
FLOOR_B = (52, 63, 82)
DESK_TOP = (168, 122, 82)
DESK_EDGE = (118, 80, 50)
DESK_LEG = (78, 52, 34)
MON_FRAME = (30, 36, 48)
MON_ON = (56, 189, 248)
MON_GREEN = (34, 197, 94)
HUD_BG = (14, 20, 34)
HUD_BORDER = (71, 85, 105)
WHITE = (248, 250, 252)
CYAN = (56, 189, 248)
GREEN = (0, 200, 140)
AMBER = (245, 175, 25)
VERM = (235, 100, 35)
PURPLE = (192, 132, 252)
MUTED = (160, 174, 192)
BLACK = (15, 20, 30)
SKIN = (242, 196, 158)
SKIN_D = (198, 140, 102)


def px(draw, x, y, w, h, col):
    draw.rectangle([x, y, x + w - 1, y + h - 1], fill=col)


def draw_plant(draw, x, y):
    # Pixel pot + leaves
    px(draw, x + 2, y + 7, 6, 5, (180, 92, 56))
    px(draw, x + 1, y + 6, 8, 2, (205, 112, 72))
    px(draw, x + 3, y + 2, 4, 4, (34, 150, 88))
    px(draw, x + 1, y + 3, 3, 3, (46, 182, 106))
    px(draw, x + 6, y + 3, 3, 3, (46, 182, 106))
    px(draw, x + 4, y + 0, 2, 3, (74, 210, 130))


def draw_bookshelf(draw, x, y):
    px(draw, x, y, 26, 22, (92, 62, 38))
    px(draw, x + 1, y + 1, 24, 20, (58, 40, 26))
    # 3 shelves of colourful pixel books
    book_cols = [(220, 75, 75), (56, 189, 248), (245, 175, 25), (0, 185, 125), (180, 110, 240), (235, 110, 50)]
    for sy in (y + 2, y + 8, y + 14):
        px(draw, x + 1, sy + 5, 24, 1, (118, 80, 50))
        bx = x + 2
        for k in range(7):
            c = book_cols[(k + sy) % len(book_cols)]
            bh = 4 if k % 2 == 0 else 5
            px(draw, bx, sy + (5 - bh), 2, bh, c)
            bx += 3


def draw_desk(draw, x, y, active=False, mon_col=MON_ON, frame=0):
    # Desk shadow
    px(draw, x + 2, y + 15, 34, 3, (34, 42, 58))
    # Legs
    px(draw, x + 2, y + 10, 3, 7, DESK_LEG)
    px(draw, x + 31, y + 10, 3, 7, DESK_LEG)
    # Desktop
    px(draw, x, y + 4, 36, 7, DESK_TOP)
    px(draw, x, y + 10, 36, 2, DESK_EDGE)
    # Monitor
    px(draw, x + 11, y - 4, 14, 9, MON_FRAME)
    screen_c = mon_col if active else (44, 62, 84)
    px(draw, x + 12, y - 3, 12, 7, screen_c)
    if active:
        # Animated scanline / code bars on pixel monitor
        blink = (frame // 3) % 3
        px(draw, x + 13, y - 2, 6 + blink, 1, WHITE)
        px(draw, x + 13, y, 8 - blink, 1, (220, 245, 255))
        px(draw, x + 13, y + 2, 5 + blink, 1, WHITE)
    # Monitor stand + keyboard
    px(draw, x + 17, y + 5, 2, 2, (80, 90, 108))
    px(draw, x + 13, y + 7, 10, 2, (200, 210, 224))
    # Mug
    px(draw, x + 28, y + 5, 3, 3, (235, 235, 240))


def draw_agent(draw, x, y, hair_col, coat_col, skin_col, glasses=False, frame=0, active=False):
    bob = -1 if (active and (frame // 3) % 2 == 0) else 0
    yy = y + bob
    # Shadow
    px(draw, x + 2, y + 15, 8, 2, (30, 38, 52))
    # Legs
    px(draw, x + 3, yy + 12, 2, 4, (36, 44, 64))
    px(draw, x + 7, yy + 12, 2, 4, (36, 44, 64))
    # Lab coat / torso
    px(draw, x + 2, yy + 6, 8, 7, coat_col)
    px(draw, x + 5, yy + 7, 2, 5, (230, 238, 248))  # inner shirt
    # Arms (typing animation when active)
    arm_dy = -1 if (active and (frame // 2) % 2 == 0) else 0
    px(draw, x + 1, yy + 7 + arm_dy, 1, 4, coat_col)
    px(draw, x + 10, yy + 7 - arm_dy, 1, 4, coat_col)
    # Head
    px(draw, x + 3, yy + 1, 6, 5, skin_col)
    # Hair
    px(draw, x + 2, yy + 0, 8, 2, hair_col)
    px(draw, x + 2, yy + 1, 1, 2, hair_col)
    px(draw, x + 9, yy + 1, 1, 2, hair_col)
    # Eyes / glasses
    if glasses:
        px(draw, x + 3, yy + 3, 2, 1, BLACK)
        px(draw, x + 7, yy + 3, 2, 1, BLACK)
        px(draw, x + 5, yy + 3, 2, 1, (90, 100, 120))
    else:
        px(draw, x + 4, yy + 3, 1, 1, BLACK)
        px(draw, x + 7, yy + 3, 1, 1, BLACK)


def draw_packet(draw, x, y, col=AMBER):
    px(draw, int(x) - 3, int(y) - 2, 6, 5, col)
    px(draw, int(x) - 2, int(y) - 1, 4, 3, WHITE)
    px(draw, int(x) - 1, int(y), 2, 1, col)


def load_font(size, bold=False):
    candidates = (
        ["/System/Library/Fonts/Supplemental/Courier New Bold.ttf", "/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"]
        if bold else
        ["/System/Library/Fonts/Supplemental/Courier New.ttf", "/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf"]
    )
    for c in candidates:
        if Path(c).exists():
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()


F_HUD_T = load_font(20, bold=True)
F_HUD_B = load_font(15, bold=True)
F_HUD_S = load_font(13, bold=False)
F_BUB = load_font(14, bold=True)
F_TAG = load_font(12, bold=True)
F_TICK = load_font(13, bold=True)

# 6 Lab Desks in logical coordinates (left 205px is the pixel lab room, right 115px is the live Stats Wallboard!)
DESKS = [
    {"id": "PI", "label": "PI Lead", "x": 16, "y": 54, "hair": (40, 28, 22), "coat": (56, 145, 220), "skin": SKIN_D, "glasses": True, "col": CYAN},
    {"id": "DE", "label": "Data Eng", "x": 84, "y": 54, "hair": (22, 22, 28), "coat": (225, 232, 240), "skin": SKIN, "glasses": False, "col": GREEN},
    {"id": "ST", "label": "Stat/Link", "x": 152, "y": 54, "hair": (135, 76, 38), "coat": (225, 232, 240), "skin": SKIN, "glasses": True, "col": PURPLE},
    {"id": "SR", "label": "Sys Rev", "x": 16, "y": 116, "hair": (30, 24, 24), "coat": (225, 232, 240), "skin": SKIN_D, "glasses": False, "col": AMBER},
    {"id": "QA", "label": "Rev #2 QA", "x": 84, "y": 116, "hair": (180, 185, 195), "coat": (210, 95, 65), "skin": SKIN, "glasses": True, "col": VERM},
    {"id": "FG", "label": "Fig Design", "x": 152, "y": 116, "hair": (85, 45, 110), "coat": (45, 165, 145), "skin": SKIN, "glasses": False, "col": CYAN},
]

# 5 Stages across the 180 frames (36 frames = 3s per stage)
STAGES = [
    {"active": [0, 1], "from": 0, "to": 1, "bub_idx": 1, "bub": "3,433 protocols & 3,824 papers!", "stage_txt": "STAGE 1: LIVE EXTRACTION"},
    {"active": [1, 2], "from": 1, "to": 2, "bub_idx": 2, "bub": "-59 Tier 1B fixes | 1,391 linked!", "stage_txt": "STAGE 2: LINKAGE & REPAIR"},
    {"active": [2, 3], "from": 2, "to": 3, "bub_idx": 3, "bub": "6-domain coding (81% OA text)!", "stage_txt": "STAGE 3: ADHERENCE RUBRIC"},
    {"active": [3, 4], "from": 3, "to": 4, "bub_idx": 4, "bub": "Kappa 0.802 | 109/109 tests PASS!", "stage_txt": "STAGE 4: BLINDED QA GATE"},
    {"active": [4, 5, 0], "from": 4, "to": 5, "bub_idx": 5, "bub": "PRISMA + aggregate repo ready!", "stage_txt": "STAGE 5: OPEN AGGREGATES"},
]

for f in range(TOTAL_FRAMES):
    stage_i = f // 36
    local_t = (f % 36) / 36.0
    st = STAGES[stage_i]

    # 1. Draw crisp logical pixel scene (320x180)
    low = Image.new("RGB", (LW, LH), WALL_DARK)
    ld = ImageDraw.Draw(low)

    # Back wall & trim (top 32px in lab room)
    px(ld, 0, 0, 206, 34, WALL_DARK)
    px(ld, 0, 32, 206, 3, WALL_TRIM)
    # Checkered pixel lab floor (x=0..205, y=35..164)
    for ty in range(35, 165, 10):
        for tx in range(0, 206, 10):
            c = FLOOR_A if ((tx // 10) + (ty // 10)) % 2 == 0 else FLOOR_B
            px(ld, tx, ty, min(10, 206 - tx), min(10, 165 - ty), c)

    # Wall decor: bookshelves, whiteboard, plants
    draw_bookshelf(ld, 8, 8)
    draw_bookshelf(ld, 172, 8)
    # Central wall whiteboard
    px(ld, 52, 7, 102, 21, (220, 232, 244))
    px(ld, 53, 8, 100, 19, (240, 246, 252))
    # Tiny colourful PRISMA diagram sketch on wall whiteboard!
    px(ld, 58, 11, 14, 4, (31, 78, 120))
    px(ld, 58, 17, 14, 4, (0, 114, 178))
    px(ld, 58, 22, 14, 3, (0, 158, 115))
    px(ld, 77, 11, 12, 4, (190, 70, 70))
    px(ld, 77, 17, 12, 4, (230, 159, 0))
    # Mini bar chart sketch on right side of whiteboard
    px(ld, 102, 19, 4, 6, GREEN)
    px(ld, 108, 12, 4, 13, AMBER)
    px(ld, 114, 17, 4, 8, VERM)
    px(ld, 120, 21, 4, 4, MUTED)
    # Live green status LED on whiteboard
    led_c = GREEN if (f // 4) % 2 == 0 else (20, 90, 60)
    px(ld, 147, 10, 3, 3, led_c)

    draw_plant(ld, 38, 22)
    draw_plant(ld, 158, 22)

    # Draw 6 desks & pixel researchers
    for idx, d in enumerate(DESKS):
        is_act = idx in st["active"]
        draw_agent(ld, d["x"] + 12, d["y"] - 14, d["hair"], d["coat"], d["skin"], d["glasses"], frame=f, active=is_act)
        draw_desk(ld, d["x"], d["y"], active=is_act, mon_col=d["col"], frame=f)

    # Animated data packet flying between desks
    d_from = DESKS[st["from"]]
    d_to = DESKS[st["to"]]
    pkt_t = min(1.0, local_t * 1.45)
    px_cur = d_from["x"] + 18 + (d_to["x"] - d_from["x"]) * pkt_t
    py_cur = d_from["y"] + 2 + (d_to["y"] - d_from["y"]) * pkt_t - math.sin(pkt_t * math.pi) * 14
    draw_packet(ld, px_cur, py_cur, col=d_to["col"])

    # Right Live Stats HUD panel (x=206..319, y=0..164)
    px(ld, 206, 0, 114, 165, HUD_BG)
    px(ld, 206, 0, 2, 165, HUD_BORDER)

    # Bottom ticker bar (y=165..179)
    px(ld, 0, 165, LW, 15, (10, 14, 24))
    px(ld, 0, 165, LW, 1, HUD_BORDER)
    # Progress pixel bar at very bottom
    pw = int(LW * (f + 1) / TOTAL_FRAMES)
    px(ld, 0, 178, pw, 2, CYAN)

    # 2. Upscale 3x with NEAREST for razor-sharp 16-bit pixel art (960x540)
    hi = low.resize((LW * SCALE, LH * SCALE), Image.Resampling.NEAREST)
    hd = ImageDraw.Draw(hi)

    # Crisp desk name tags
    for idx, d in enumerate(DESKS):
        tx = d["x"] * SCALE
        ty = (d["y"] + 18) * SCALE
        is_act = idx in st["active"]
        bg_c = (20, 34, 56) if is_act else (18, 24, 38)
        hd.rounded_rectangle([tx - 2, ty, tx + 110, ty + 20], radius=4, fill=bg_c, outline=d["col"] if is_act else HUD_BORDER, width=1)
        hd.text((tx + 6, ty + 3), d["label"], fill=WHITE if is_act else MUTED, font=F_TAG)

    # Pixel speech bubble above active specialist
    if local_t > 0.12:
        bd = DESKS[st["bub_idx"]]
        bx = max(16, min(330, bd["x"] * SCALE - 30))
        by = max(18, bd["y"] * SCALE - 82)
        btxt = st["bub"]
        tw = len(btxt) * 9 + 20
        if bx + tw > 604:
            bx = 604 - tw
        hd.rounded_rectangle([bx, by, bx + tw, by + 32], radius=6, fill=(248, 250, 252), outline=bd["col"], width=2)
        hd.text((bx + 10, by + 8), btxt, fill=(15, 23, 42), font=F_BUB)

    # Crisp text on Right Live Stats Wallboard (x = 632..950)
    hx = 636
    hd.text((hx, 14), "BRUMMIE LAB", fill=CYAN, font=F_HUD_T)
    hd.text((hx, 38), "LIVE CPRD STATS", fill=MUTED, font=F_HUD_S)
    hd.line([(hx, 58), (942, 58)], fill=HUD_BORDER, width=1)

    # Stage badge
    hd.rounded_rectangle([hx, 68, 942, 94], radius=4, fill=(28, 44, 72), outline=CYAN, width=1)
    hd.text((hx + 10, 74), st["stage_txt"], fill=CYAN, font=F_HUD_S)

    # Live counters that unlock progressively across stages
    prog_all = min(1.0, (f + 10) / 36.0)
    n_app = int(3433 * prog_all) if stage_i == 0 else 3433
    n_bib = int(3824 * prog_all) if stage_i == 0 else 3824
    n_ext = 0 if stage_i == 0 else (int(341 * min(1.0, local_t * 1.3)) if stage_i == 1 else 341)
    n_lnk = 0 if stage_i == 0 else (int(1391 * min(1.0, local_t * 1.3)) if stage_i == 1 else 1391)

    stat_rows = [
        ("Approved studies", f"{n_app:,}", CYAN),
        ("CPRD bibliography", f"{n_bib:,}", CYAN),
        ("External papers", f"+{n_ext:,}" if n_ext else "...", GREEN),
        ("Linked pairs", f"{n_lnk:,}" if n_lnk else "...", WHITE),
        ("OA full text", "81.2%" if stage_i >= 2 else "...", GREEN),
        ("Aligned", "7.5% (105)" if stage_i >= 2 else "...", GREEN),
        ("Partial aligned", "77.0% (1,071)" if stage_i >= 2 else "...", AMBER),
        ("Discrepant", "11.4% (7.8% drift)" if stage_i >= 2 else "...", VERM),
        ("Union (multi)", "27.9% -> 4.5%" if stage_i >= 3 else "...", PURPLE),
        ("Blinded kappa", "0.802 (n=83)" if stage_i >= 3 else "...", GREEN),
        ("Pytest suite", "109 / 109 PASS" if stage_i >= 3 else "...", GREEN),
    ]
    sy = 108
    for lbl, val, col in stat_rows:
        hd.text((hx, sy), lbl, fill=MUTED, font=F_HUD_S)
        hd.text((hx + 148, sy), val, fill=col, font=F_HUD_B)
        sy += 33

    # Bottom disclaimer ticker
    hd.text((16, 503), "PRELIMINARY AI-ASSISTED WORKFLOW (NOT YET HUMAN-VERIFIED)  |  github.com/IllinGani/cprd-protocol-adherence",
            fill=AMBER, font=F_TICK)

    hi.save(TMP / f"frame_{f:04d}.png")

gif_out = OUT_DIR / "brummie_lab_cprd_demo.gif"
mp4_out = OUT_DIR / "brummie_lab_cprd_demo.mp4"

# Encode crisp MP4
subprocess.run([
    "ffmpeg", "-y", "-framerate", str(FPS),
    "-i", str(TMP / "frame_%04d.png"),
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart",
    str(mp4_out),
], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# Encode crisp nearest-neighbour palette GIF (720px wide, 12fps)
pal = TMP / "pal.png"
subprocess.run([
    "ffmpeg", "-y", "-i", str(mp4_out),
    "-vf", "fps=12,scale=840:-1:flags=neighbor,palettegen=max_colors=128:stats_mode=diff",
    str(pal),
], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
subprocess.run([
    "ffmpeg", "-y", "-i", str(mp4_out), "-i", str(pal),
    "-lavfi", "fps=12,scale=840:-1:flags=neighbor[x];[x][1:v]paletteuse=dither=none",
    str(gif_out),
], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

shutil.copy2(TMP / "frame_0020.png", "/tmp/pix_s1.png")
shutil.copy2(TMP / "frame_0095.png", "/tmp/pix_s3.png")
shutil.copy2(TMP / "frame_0160.png", "/tmp/pix_s5.png")

print(f"Rendered pixel-art GIF: {gif_out} ({gif_out.stat().st_size:,} bytes)")
print(f"Rendered pixel-art MP4: {mp4_out} ({mp4_out.stat().st_size:,} bytes)")
