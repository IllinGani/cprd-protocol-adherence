#!/usr/bin/env python3
"""Record a live animated GIF + MP4 directly from the REAL Brummie Researcher Lab pixel-art UI playing back the CPRD study."""

import json
import shutil
import subprocess
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = Path("/Users/simple/teamwork_projects/cprd_protocol_adherence")
LAB_HTML = Path("/Users/simple/.gemini/config/plugins/brummie-researcher-lab/ui/dist/lab.html")
OUT_DIR = BASE / "outputs/figures"
TMP = Path("/tmp/real_lab_frames")
if TMP.exists():
    shutil.rmtree(TMP)
TMP.mkdir(parents=True, exist_ok=True)


def base_agents():
    specs = [
        ("pi", "Principal Investigator", "#38BDF8", 1, "Central Hub", "Lab Coordinator & Synthesis"),
        ("quantitative-statistician", "Quantitative & Statistician", "#10B981", 1, "Empirical & Policy Wing", "Data pipelines, linkage & bias audits"),
        ("public-health-reviewer", "Public Health & Systematic Reviewer", "#14B8A6", 1, "Empirical & Policy Wing", "6-domain adherence rubric & multiplicity"),
        ("peer-reviewer", "Peer Reviewer #2", "#F43F5E", 1, "Publishing & Governance Wing", "Blinded kappa audit & empirical challenge"),
        ("scientific-figure-designer", "Scientific Figure Designer", "#FB923C", 1, "Visualisation Hub", "PRISMA 2020 & Okabe-Ito figures"),
        ("academic-editor", "Academic Editor", "#3B82F6", 1, "Publishing & Governance Wing", "Methods synthesis & UK English polish"),
        ("lab-administrator", "Lab Administrator", "#F59E0B", 1, "Publishing & Governance Wing", "Governance, privacy & aggregate packs"),
        ("economist", "Economist", "#FBBF24", 1, "Empirical & Policy Wing", "Policy impact & evaluation"),
        ("qualitative-researcher", "Qualitative Researcher", "#A78BFA", 1, "Community & Triangulation Wing", "Qualitative synthesis"),
        ("mixed-methods-researcher", "Mixed Methods Researcher", "#06B6D4", 1, "Community & Triangulation Wing", "Triangulation & joint displays"),
        ("ppie-officer", "PPIE Officer", "#EC4899", 1, "Community & Triangulation Wing", "Plain-English public transparency"),
    ]
    out = []
    for aid, name, acc, fl, wing, spec in specs:
        out.append({
            "id": aid, "name": name, "short": name, "accent": acc, "floor": fl,
            "department": "research", "wing": wing, "skills": [], "specialty": spec,
            "status": "idle", "activity": "At station", "role": name, "model_tier": "full",
            "current_task": "", "last_ts": 0, "message_count": 0, "tools_used": [],
        })
    return out


def make_snapshot(step_idx, active_focus, updates, messages):
    now = int(time.time() * 1000) + step_idx * 1000
    agents = base_agents()
    amap = {a["id"]: a for a in agents}
    for aid, upd in updates.items():
        amap[aid].update(upd)
        amap[aid]["last_ts"] = now
    active_c = sum(1 for a in agents if a["status"] == "working" and a["id"] != "pi")
    done_c = sum(1 for a in agents if a["status"] == "done" and a["id"] != "pi")
    return {
        "server_time": now,
        "active_session_id": "cprd-protocol-adherence",
        "session_title": "CPRD Protocol Transparency Feasibility (n = 1,391 pairs | Preliminary AI-Assisted)",
        "active_focus": active_focus,
        "sessions": [{"id": "cprd-protocol-adherence", "title": "CPRD Protocol Adherence", "last_seen": now, "subagent_count": 6}],
        "stats": {
            "active_specialists": active_c,
            "floor1_active": active_c,
            "floor2_active": 0,
            "completed_specialists": done_c,
            "total_specialists": len(agents) - 1,
            "total_messages": len(messages),
        },
        "agents": agents,
        "messages": messages,
    }


t0 = int(time.time() * 1000)
MSGS = [
    {"id": "m1", "ts": t0 + 1000, "from": "pi", "to": "quantitative-statistician", "kind": "delegate",
     "text": "Extract live CPRD portals (3,433 studies & 3,824 papers) + Europe PMC/OpenAlex search"},
    {"id": "m2", "ts": t0 + 2000, "from": "quantitative-statistician", "to": "public-health-reviewer", "kind": "message",
     "text": "Linked 1,391 pairs (81.2% OA full text; -59 Tier 1B fixes; +341 external papers; 94.4% precision)"},
    {"id": "m3", "ts": t0 + 3000, "from": "public-health-reviewer", "to": "peer-reviewer", "kind": "message",
     "text": "6-domain coding done: 7.5% aligned, 77.0% partial, 11.4% discrepant (7.8% true drift); union 27.9% -> 4.5%"},
    {"id": "m4", "ts": t0 + 4000, "from": "peer-reviewer", "to": "scientific-figure-designer", "kind": "message",
     "text": "Blinded QA PASS: kappa = 0.802 (n=83), 109/109 pytests, 59/59 locked metrics reconciled"},
    {"id": "m5", "ts": t0 + 5000, "from": "scientific-figure-designer", "to": "pi", "kind": "reply",
     "text": "PRISMA 2020 + Research Topic figures & aggregate-only GitHub repo ready (human review next)"},
]

SNAPSHOTS = [
    make_snapshot(
        0,
        "3,433 CPRD studies & 3,824 papers | Starting live extraction & external search",
        {"pi": {"status": "working", "activity": "Coordinating CPRD feasibility run"}},
        [],
    ),
    make_snapshot(
        1,
        "Stage 1: 3,433 Approved Studies & 3,824 Bibliography papers extracted (0 failed) + 2,585 EPMC/OpenAlex queries",
        {
            "pi": {"status": "working", "activity": "Delegating extraction & enrichment"},
            "quantitative-statistician": {"status": "working", "activity": "Scraping CPRD + Europe PMC/OpenAlex", "message_count": 1},
            "lab-administrator": {"status": "working", "activity": "Logging manifests & privacy guards"},
        },
        MSGS[:1],
    ),
    make_snapshot(
        2,
        "Stage 2: 1,391 linked pairs (1,101 protocols, 81.2% OA full text) | -59 Tier 1B fixes | 94.4% IPW precision",
        {
            "pi": {"status": "working", "activity": "Monitoring linkage audit"},
            "quantitative-statistician": {"status": "done", "activity": "1,391 pairs linked (94.4% precision)", "message_count": 2},
            "public-health-reviewer": {"status": "working", "activity": "Scoring 6 adherence domains", "message_count": 1},
            "lab-administrator": {"status": "done", "activity": "Aggregate-only guard verified"},
        },
        MSGS[:2],
    ),
    make_snapshot(
        3,
        "Stage 3: 7.5% aligned | 77.0% partial | 11.4% discrepant (7.8% true drift) | Multi-paper union 27.9% -> 4.5%",
        {
            "pi": {"status": "working", "activity": "Reviewing multiplicity sensitivity"},
            "quantitative-statistician": {"status": "done", "activity": "Linkage verified", "message_count": 2},
            "public-health-reviewer": {"status": "done", "activity": "1,391 pairs coded (union 4.5%)", "message_count": 2},
            "peer-reviewer": {"status": "working", "activity": "Blinded kappa & 109 pytest QA", "message_count": 1},
            "lab-administrator": {"status": "done", "activity": "Aggregate-only guard verified"},
        },
        MSGS[:3],
    ),
    make_snapshot(
        4,
        "Stage 4: Blinded kappa = 0.802 (n=83) | 109/109 pytests PASS | 59/59 metrics reconciled",
        {
            "pi": {"status": "working", "activity": "Checking Gate 2 QA pass"},
            "quantitative-statistician": {"status": "done", "activity": "Linkage verified", "message_count": 2},
            "public-health-reviewer": {"status": "done", "activity": "Adherence rubric complete", "message_count": 2},
            "peer-reviewer": {"status": "done", "activity": "QA PASS: kappa 0.802, 109/109 tests", "message_count": 2},
            "scientific-figure-designer": {"status": "working", "activity": "Rendering PRISMA 2020 & topic heatmap", "message_count": 1},
            "lab-administrator": {"status": "done", "activity": "Aggregate-only guard verified"},
        },
        MSGS[:4],
    ),
    make_snapshot(
        5,
        "Done (Aggregate-Only Open Repo): 1,391 pairs | 81.2% OA | 7.8% true drift | Human verification required next",
        {
            "pi": {"status": "done", "activity": "Aggregate synthesis complete"},
            "quantitative-statistician": {"status": "done", "activity": "1,391 pairs linked", "message_count": 2},
            "public-health-reviewer": {"status": "done", "activity": "Union discrepancy 4.5%", "message_count": 2},
            "peer-reviewer": {"status": "done", "activity": "109/109 tests PASS", "message_count": 2},
            "scientific-figure-designer": {"status": "done", "activity": "PRISMA + figures published", "message_count": 2},
            "lab-administrator": {"status": "done", "activity": "Zero person-level data in repo"},
        },
        MSGS[:5],
    ),
]

# Build host wrapper HTML embedding the real lab.html inside an iframe and speaking MCP Apps postMessage protocol
lab_src = LAB_HTML.read_text(encoding="utf-8")
host_html = """<!doctype html>
<html>
<head><meta charset="utf-8"><style>html,body,iframe{margin:0;padding:0;width:100%;height:100%;border:0;overflow:hidden;background:#0f172a;}</style></head>
<body>
<iframe id="lab" sandbox="allow-scripts allow-same-origin"></iframe>
<script>
const iframe = document.getElementById('lab');
window.__labReady = false;
window.addEventListener('message', (ev) => {
  const msg = ev.data;
  if (!msg || typeof msg !== 'object') return;
  if (msg.method === 'ui/initialize' && msg.id !== undefined) {
    iframe.contentWindow.postMessage({
      jsonrpc: '2.0',
      id: msg.id,
      result: {
        protocolVersion: '2026-01-26',
        hostInfo: { name: 'BrummieRecorder', version: '1.0.0' },
        hostCapabilities: {},
        hostContext: { theme: 'dark' }
      }
    }, '*');
    window.__labReady = true;
  } else if (msg.method === 'tools/call' && msg.id !== undefined) {
    // Ignore background poll cleanly
    iframe.contentWindow.postMessage({ jsonrpc: '2.0', id: msg.id, result: { content: [] } }, '*');
  }
});
window.__pushSnapshot = (snap) => {
  iframe.contentWindow.postMessage({
    jsonrpc: '2.0',
    method: 'ui/notifications/tool-result',
    params: { content: [], structuredContent: snap }
  }, '*');
};
</script>
</body>
</html>"""

with sync_playwright() as p:
    browser = p.chromium.launch(
        executable_path="/Users/simple/Library/Caches/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-mac-arm64/chrome-headless-shell",
        headless=True,
    )
    context = browser.new_context(viewport={"width": 1200, "height": 760}, device_scale_factor=1)
    page = context.new_page()
    page.set_content(host_html)
    # Inject real lab.html into iframe srcdoc
    page.evaluate("(html) => { document.getElementById('lab').srcdoc = html; }", lab_src)
    page.wait_for_function("() => window.__labReady === true", timeout=15000)
    time.sleep(0.4)

    # Push initial snapshot first
    page.evaluate("(s) => window.__pushSnapshot(s)", SNAPSHOTS[0])
    time.sleep(0.5)

    frame_idx = 0
    # Capture 15 frames on initial state, then 26 frames per subsequent stage (~2.6s each at 10fps -> ~14.5s total)
    for idx, snap in enumerate(SNAPSHOTS):
        if idx > 0:
            page.evaluate("(s) => window.__pushSnapshot(s)", snap)
        n_frames = 14 if idx == 0 else (30 if idx == len(SNAPSHOTS) - 1 else 25)
        for _ in range(n_frames):
            page.screenshot(path=str(TMP / f"frame_{frame_idx:04d}.png"))
            frame_idx += 1
            time.sleep(0.09)

    browser.close()

print(f"Captured {frame_idx} live frames from real Brummie Researcher Lab UI.")

mp4_out = OUT_DIR / "brummie_lab_cprd_demo.mp4"
gif_out = OUT_DIR / "brummie_lab_cprd_demo.gif"

subprocess.run([
    "ffmpeg", "-y", "-framerate", "10",
    "-i", str(TMP / "frame_%04d.png"),
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-movflags", "+faststart",
    str(mp4_out),
], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

pal = TMP / "pal.png"
subprocess.run([
    "ffmpeg", "-y", "-i", str(mp4_out),
    "-vf", "fps=10,scale=920:-1:flags=lanczos,palettegen=max_colors=160:stats_mode=diff",
    str(pal),
], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
subprocess.run([
    "ffmpeg", "-y", "-i", str(mp4_out), "-i", str(pal),
    "-lavfi", "fps=10,scale=920:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=3",
    str(gif_out),
], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# Save 2 preview keyframes
shutil.copy2(TMP / f"frame_{min(frame_idx-1, 45):04d}.png", "/tmp/reallab_mid.png")
shutil.copy2(TMP / f"frame_{frame_idx-5:04d}.png", "/tmp/reallab_end.png")

print(f"Encoded REAL Lab MP4: {mp4_out} ({mp4_out.stat().st_size:,} bytes)")
print(f"Encoded REAL Lab GIF: {gif_out} ({gif_out.stat().st_size:,} bytes)")
