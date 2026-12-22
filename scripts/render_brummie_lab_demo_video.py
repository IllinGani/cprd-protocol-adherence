#!/usr/bin/env python3
"""Render a crisp 20-second explainer video (MP4 + GitHub-ready GIF) demonstrating how the Brummie Researcher Lab was used on the CPRD study."""

import math
import shutil
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

BASE = Path("/Users/simple/teamwork_projects/cprd_protocol_adherence")
OUT_DIR = BASE / "outputs/figures"
TMP_FRAMES = Path("/tmp/brummie_lab_demo_frames")
if TMP_FRAMES.exists():
    shutil.rmtree(TMP_FRAMES)
TMP_FRAMES.mkdir(parents=True, exist_ok=True)

W, H = 1280, 720
FPS = 24
SCENE_SEC = 4
N_SCENES = 5
TOTAL_FRAMES = FPS * SCENE_SEC * N_SCENES  # 480 frames = 20s

# Palette (clean dark-navy Brummie Lab card theme + Okabe-Ito accents)
BG = (15, 23, 42)          # slate-900
CARD = (30, 41, 59)        # slate-800
CARD_BORDER = (51, 65, 85) # slate-700
WHITE = (248, 250, 252)
MUTED = (148, 163, 184)
BLUE = (56, 189, 248)      # sky-400
TEAL = (0, 158, 115)       # Okabe-Ito green
AMBER = (230, 159, 0)      # Okabe-Ito orange
VERM = (213, 94, 0)        # Okabe-Ito vermilion
PURPLE = (168, 85, 247)    # purple-500
GREY = (153, 153, 153)

def load_font(size, bold=False):
    candidates = (
        ["/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc", "/Library/Fonts/Arial Bold.ttf"]
        if bold else
        ["/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc", "/Library/Fonts/Arial.ttf"]
    )
    for c in candidates:
        if Path(c).exists():
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()

F_H1 = load_font(44, bold=True)
F_H2 = load_font(30, bold=True)
F_H3 = load_font(23, bold=True)
F_BODY = load_font(21, bold=False)
F_SMALL = load_font(17, bold=False)
F_TINY = load_font(15, bold=False)
F_BIG_NUM = load_font(52, bold=True)

def ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3

def rounded_card(draw, xy, radius=16, fill=CARD, outline=CARD_BORDER, width=2):
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)

def draw_header(draw, scene_idx, subtitle):
    # Top brand bar
    draw.rectangle([0, 0, W, 68], fill=(10, 16, 30))
    draw.text((44, 18), "BRUMMIE RESEARCHER LAB", fill=BLUE, font=F_H3)
    draw.text((390, 22), f"|  {subtitle}", fill=MUTED, font=F_BODY)
    # Step pills top-right
    for i in range(N_SCENES):
        x = W - 210 + i * 34
        col = BLUE if i == scene_idx else (51, 65, 85)
        draw.rounded_rectangle([x, 24, x + 22, 44], radius=6, fill=col)

def draw_footer(draw, frame_idx):
    draw.rectangle([0, H - 46, W, H], fill=(10, 16, 30))
    draw.text((44, H - 34),
              "Exploratory AI-assisted feasibility workflow (not yet verified by human epidemiologists)  |  illingani.co.uk",
              fill=MUTED, font=F_TINY)
    # Progress bar along bottom edge
    prog_w = int(W * (frame_idx + 1) / TOTAL_FRAMES)
    draw.rectangle([0, H - 5, prog_w, H], fill=BLUE)

def render_scene_0(draw, p):
    # Scene 1: Title & Multi-Agent Team
    draw_header(draw, 0, "Multi-Agent Meta-Research Workflow")
    draw.text((70, 120), "How the Brummie Researcher Lab", fill=WHITE, font=F_H1)
    draw.text((70, 176), "Audited Public CPRD Study Transparency", fill=BLUE, font=F_H1)
    draw.text((70, 245), "Comparing live CPRD approved summaries against published literature at scale", fill=MUTED, font=F_BODY)

    agents = [
        ("PI Coordinator", "Scope, ethics & gates", BLUE),
        ("Data Engineer", "Live scraping & APIs", TEAL),
        ("Statistician", "Linkage & bias repair", PURPLE),
        ("Systematic Reviewer", "6-domain rubric", AMBER),
        ("Blinded QA / Rev #2", "Kappa & 109 pytests", VERM),
        ("Figure Designer", "PRISMA & Okabe-Ito", BLUE),
    ]
    for i, (name, desc, col) in enumerate(agents):
        appear = ease_out((p - i * 0.08) / 0.35)
        if appear <= 0.02:
            continue
        col_i = i % 3
        row_i = i // 3
        x = 70 + col_i * 385
        y = 325 + row_i * 145 + int((1 - appear) * 28)
        rounded_card(draw, [x, y, x + 360, y + 118], outline=col, width=2)
        draw.rounded_rectangle([x + 18, y + 22, x + 32, y + 96], radius=5, fill=col)
        draw.text((x + 48, y + 24), name, fill=WHITE, font=F_H3)
        draw.text((x + 48, y + 62), desc, fill=MUTED, font=F_SMALL)

def render_scene_1(draw, p):
    # Scene 2: Extraction & External Discovery counters
    draw_header(draw, 1, "Stage 1: Live Extraction & External Search")
    draw.text((70, 108), "1. Full Live Extraction & External Discovery", fill=WHITE, font=F_H2)
    draw.text((70, 152), "Authenticated portal scraping + PubMed, Europe PMC, OpenAlex & EJE 2025 cross-check", fill=MUTED, font=F_BODY)

    cards = [
        (3433, "CPRD Approved Studies", "3,346 protocols + 87 feasibility (0 failed)", BLUE),
        (3824, "CPRD Bibliography Entries", "97.6% abstracts | 47.6% OA full-text XML", TEAL),
        (2585, "Unmatched Protocols Searched", "100% queried in Europe PMC + OpenAlex", PURPLE),
        (341, "External Research Papers Found", "Published outside CPRD Bibliography (+25 MOESM2)", AMBER),
    ]
    for i, (target, label, sub, col) in enumerate(cards):
        t_anim = ease_out((p - i * 0.08) / 0.50)
        val = int(round(target * t_anim))
        col_i = i % 2
        row_i = i // 2
        x = 70 + col_i * 580
        y = 215 + row_i * 215
        rounded_card(draw, [x, y, x + 550, y + 185], outline=col, width=2)
        draw.text((x + 30, y + 24), f"{val:,}", fill=col, font=F_BIG_NUM)
        draw.text((x + 30, y + 94), label, fill=WHITE, font=F_H3)
        draw.text((x + 30, y + 132), sub, fill=MUTED, font=F_SMALL)

def render_scene_2(draw, p):
    # Scene 3: Linkage, Tier 1B Repair & Audit
    draw_header(draw, 2, "Stage 2: Linkage, Collision Repair & Audit")
    draw.text((70, 108), "2. Bidirectional Linkage & Automated Quality Guards", fill=WHITE, font=F_H2)
    draw.text((70, 152), "Tiered protocol-ID + title/author cascade with stratified independent audit", fill=MUTED, font=F_BODY)

    steps = [
        ("Tier 1B Collision Repair", "Audited 62 zero-padded ID pairs (e.g. 20_177 vs 20_000177); removed 59 false collisions", VERM),
        ("Non-Results Filtering", "Excluded 28 linked protocol papers, letters, preprints & errata from primary denominator", AMBER),
        ("Final Linked Cohort", "1,391 empirical-results pairs across 1,101 protocols (81.2% open-access full text)", TEAL),
    ]
    for i, (ttl, desc, col) in enumerate(steps):
        appear = ease_out((p - i * 0.12) / 0.35)
        if appear <= 0.02:
            continue
        y = 215 + i * 118 + int((1 - appear) * 20)
        rounded_card(draw, [70, y, 790, y + 96], outline=col, width=2)
        draw.rounded_rectangle([88, y + 18, 100, y + 78], radius=4, fill=col)
        draw.text((118, y + 16), ttl, fill=WHITE, font=F_H3)
        draw.text((118, y + 52), desc, fill=MUTED, font=F_SMALL)

    # Right audit panel
    a_p = ease_out((p - 0.25) / 0.45)
    rounded_card(draw, [825, 215, 1210, 547], outline=BLUE, width=2)
    draw.text((855, 238), "Independent Linkage Audit", fill=BLUE, font=F_H3)
    metrics = [
        ("94.4%", "IPW Precision (n = 190)", TEAL),
        ("57.6%", "IPW Recall (internal)", BLUE),
        ("100.0%", "External Audit (50 / 50)", TEAL),
        ("44.1%", "2015–2021 Protocols Linked", PURPLE),
    ]
    for j, (mval, mlab, mcol) in enumerate(metrics):
        my = 295 + j * 62
        if a_p > j * 0.18:
            draw.text((855, my), mval, fill=mcol, font=F_H2)
            draw.text((995, my + 8), mlab, fill=WHITE, font=F_SMALL)

def render_scene_3(draw, p):
    # Scene 4: Six-Domain Adherence, Multiplicity & QA Gates
    draw_header(draw, 3, "Stage 3: 6-Domain Coding, Multiplicity & QA")
    draw.text((70, 108), "3. Six-Domain Adherence & Multiplicity Sensitivity", fill=WHITE, font=F_H2)
    draw.text((70, 152), "Data linkages, design/population, exposure, comparator, outcomes, and analysis (n = 1,391)", fill=MUTED, font=F_BODY)

    # Animated 100% stacked bar
    bar_x, bar_y, bar_w, bar_h = 70, 218, 1140, 68
    bar_p = ease_out(p / 0.55)
    segs = [
        (7.5, "7.5%", TEAL),
        (77.0, "Partially Aligned 77.0%", AMBER),
        (11.4, "11.4%", VERM),
        (4.1, "4.1%", GREY),
    ]
    cur_x = bar_x
    for pct, lbl, col in segs:
        sw = int(bar_w * (pct / 100.0) * bar_p)
        if sw > 2:
            draw.rectangle([cur_x, bar_y, cur_x + sw, bar_y + bar_h], fill=col)
            if sw > 55 and bar_p > 0.65:
                draw.text((cur_x + 12, bar_y + 22), lbl, fill=(15, 23, 42) if col != VERM else WHITE, font=F_SMALL)
        cur_x += sw

    # Legend below bar
    leg_items = [("Aligned (105)", TEAL), ("Partially aligned (1,071)", AMBER), ("Discrepant (158; 109 true drift)", VERM), ("Unverifiable (57)", GREY)]
    lx = 70
    for lbl, col in leg_items:
        draw.rectangle([lx, 304, lx + 16, 320], fill=col)
        draw.text((lx + 24, 302), lbl, fill=MUTED, font=F_SMALL)
        lx += 275 if "Discrepant" not in lbl else 340

    # Two bottom highlight cards
    c_p = ease_out((p - 0.25) / 0.45)
    if c_p > 0.05:
        rounded_card(draw, [70, 360, 625, 620], outline=PURPLE, width=2)
        draw.text((98, 384), "Multi-Paper Umbrella Protocols", fill=PURPLE, font=F_H3)
        draw.text((98, 428), "210 of 1,101 protocols produced 2–5 papers.", fill=WHITE, font=F_BODY)
        draw.text((98, 466), "Evaluating papers jointly (union check) drops", fill=MUTED, font=F_BODY)
        draw.text((98, 498), "multi-paper discrepancy from:", fill=MUTED, font=F_BODY)
        draw.text((98, 542), "27.9%  -->  4.5%", fill=TEAL, font=F_H1)

        rounded_card(draw, [655, 360, 1210, 620], outline=TEAL, width=2)
        draw.text((683, 384), "Automated & Blinded QA Gates", fill=TEAL, font=F_H3)
        qa_lines = [
            "• Blinded secondary review (n = 83): kappa = 0.802",
            "• Quadratic weighted kappa = 0.847 (0 unresolved)",
            "• Automated test suite: 109 / 109 pytest passed",
            "• Metric lock check: 59 / 59 reconciled (0 errors)",
        ]
        for k, qln in enumerate(qa_lines):
            draw.text((683, 434 + k * 40), qln, fill=WHITE, font=F_SMALL)

def render_scene_4(draw, p):
    # Scene 5: Open Aggregate Repo & Human Verification Next Step
    draw_header(draw, 4, "Open Code, Aggregate Findings & Next Steps")
    draw.text((70, 125), "Open Science Infrastructure, Not Blame", fill=WHITE, font=F_H1)
    draw.text((70, 186), "Aggregate-only code, PRISMA flow & clinical-topic summaries on GitHub", fill=BLUE, font=F_H3)

    rounded_card(draw, [70, 255, 1210, 415], outline=AMBER, width=3)
    draw.text((100, 280), "IMPORTANT DISCLAIMER: HUMAN VERIFICATION REQUIRED", fill=AMBER, font=F_H3)
    draw.text((100, 322), "Full CPRD protocols and approved ISAC/RDG amendments are confidential.", fill=WHITE, font=F_BODY)
    draw.text((100, 358), "These AI-assisted findings have not yet been verified by human epidemiologists.", fill=MUTED, font=F_BODY)

    rounded_card(draw, [70, 455, 1210, 610], outline=TEAL, width=2)
    draw.text((100, 480), "Explore the open aggregate repository:", fill=MUTED, font=F_BODY)
    draw.text((100, 520), "github.com/IllinGani/cprd-protocol-adherence", fill=WHITE, font=F_H2)
    draw.text((100, 566), "Brummie Researcher Lab  |  illingani.co.uk  |  #OpenScience #MetaResearch", fill=TEAL, font=F_SMALL)


for f_idx in range(TOTAL_FRAMES):
    scene_idx = f_idx // (FPS * SCENE_SEC)
    local_p = (f_idx % (FPS * SCENE_SEC)) / float(FPS * SCENE_SEC)
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    if scene_idx == 0:
        render_scene_0(draw, local_p)
    elif scene_idx == 1:
        render_scene_1(draw, local_p)
    elif scene_idx == 2:
        render_scene_2(draw, local_p)
    elif scene_idx == 3:
        render_scene_3(draw, local_p)
    else:
        render_scene_4(draw, local_p)
    draw_footer(draw, f_idx)
    img.save(TMP_FRAMES / f"frame_{f_idx:04d}.png")

mp4_path = OUT_DIR / "brummie_lab_cprd_demo.mp4"
gif_path = OUT_DIR / "brummie_lab_cprd_demo.gif"

# Encode H.264 MP4
subprocess.run([
    "ffmpeg", "-y", "-framerate", str(FPS),
    "-i", str(TMP_FRAMES / "frame_%04d.png"),
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-movflags", "+faststart",
    str(mp4_path),
], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# Encode crisp lightweight GIF for GitHub README inline playback
palette_path = TMP_FRAMES / "palette.png"
subprocess.run([
    "ffmpeg", "-y", "-i", str(mp4_path),
    "-vf", "fps=10,scale=840:-1:flags=lanczos,palettegen=max_colors=128",
    str(palette_path),
], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
subprocess.run([
    "ffmpeg", "-y", "-i", str(mp4_path), "-i", str(palette_path),
    "-lavfi", "fps=10,scale=840:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=3",
    str(gif_path),
], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# Copy preview keyframes for visual QA
shutil.copy2(TMP_FRAMES / "frame_0070.png", "/tmp/demo_scene1.png")
shutil.copy2(TMP_FRAMES / "frame_0170.png", "/tmp/demo_scene2.png")
shutil.copy2(TMP_FRAMES / "frame_0270.png", "/tmp/demo_scene3.png")
shutil.copy2(TMP_FRAMES / "frame_0370.png", "/tmp/demo_scene4.png")
shutil.copy2(TMP_FRAMES / "frame_0450.png", "/tmp/demo_scene5.png")

print(f"Rendered MP4: {mp4_path} ({mp4_path.stat().st_size:,} bytes)")
print(f"Rendered GIF: {gif_path} ({gif_path.stat().st_size:,} bytes)")
