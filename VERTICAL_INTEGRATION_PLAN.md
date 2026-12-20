# FREEFALL // ULTRON v2.0 — Vertical Integration Architecture & Roadmap

Everything that worked best across **FreeFall // ULTRON**, **guuguugaagaa**, and **DeskDive** has been vertically integrated natively into a single Windows desktop intelligence: **`FREEFALL // ULTRON`** (`E:\anti-gravity\freefall`).

---

## Vertically Integrated 6-Layer Stack

```
┌──────────────────────────────────────────────────────────────────────┐
│ 1. HUD & Visual Layer (60 FPS PySide6, WDA_EXCLUDEFROMCAPTURE)       │
│    - Floating Ultron/JARVIS arc-reactor orb (60 FPS active / 20 idle)│
│    - Tapered crimson/cyan holographic cursor comet trail             │
│    - Dual-ring click ripples, GUIDE tutor rings, live [1..48] badges │
├──────────────────────────────────────────────────────────────────────┤
│ 2. Perception Layer (`perception.py` + `privacy.py`)                 │
│    - High-DPI mss diff-gated capture (zero redundant JPEG encoding)  │
│    - Windows UI Automation Set-of-Mark `[1..48]` anti-overlap badges │
│    - PrivacyGuard hard floor (auto-pauses on UAC, 1Password, banking)│
├──────────────────────────────────────────────────────────────────────┤
│ 3. Sub-5 ms Local Reflex Router (`instant_commands.py`)              │
│    - Instant voice/text commands without LLM latency or API quota    │
│    - Apps, URLs, scroll, tabs, media, `click 4`, `#NUM`, GUIDE, STOP │
├──────────────────────────────────────────────────────────────────────┤
│ 4. Multi-Tier Brain & Voice (`gemini.py`, `hybrid_agent.py`)         │
│    - Gemini 4 Live duplex voice (`Charon` baritone, MEDIUM res)      │
│    - Hybrid planner cascade: `gemini-3.5-flash-lite` -> `gemini-4-   │
│      helium` (with bounded thinkingBudget=256) -> flash-lite-latest  │
│    - Offline Ollama fallback + local Phonon / SAPI TTS + wake word   │
├──────────────────────────────────────────────────────────────────────┤
│ 5. 120 Hz Minimum-Jerk Motor (`executor.py`)                         │
│    - Scoped Windows 1 ms multimedia timer (`winmm` timeBeginPeriod)  │
│    - Quintic smootherstep: t^3 * (t * (6t - 15) + 10)                │
│    - `click_element`, `type_into`, `action_block`, `guide_highlight` │
│    - Physical input takeover pause + Esc x2 global kill switch       │
├──────────────────────────────────────────────────────────────────────┤
│ 6. Safety, Workflows, Audit & Native MCP                             │
│    - Smart / Per-Action / Turbo / Dry-Run / GUIDE modes              │
│    - Named multi-step macros (`workflows.json`) + `audit.jsonl`      │
│    - Native `--doctor --json` + JSON-RPC 2.0 `--mcp` stdio server    │
└──────────────────────────────────────────────────────────────────────┘
```

## What Was Removed
- Standalone `E:\anti-gravity\deskdive` (stock DeskDive v0.3.0)
- Standalone `E:\anti-gravity\deskdive-ultron` (Rust fork + `w64devkit` toolchain)
- Standalone `E:\anti-gravity\guuguugaagaa` (merged natively into `FREEFALL // ULTRON`)
- External `deskdive_bridge.py` subprocess wrapper and `C:\Users\wi\.config\deskdive`
- `E:\anti-gravity\deskdive\bin` from User `PATH`

## Iterative Roadmap ("Slowly But Surely")
1. **Milestone 2.1 — Better Vision & Grounding**
   - Selective OCR fallback for non-UIA Electron/canvas apps (games, Figma, PDFs).
   - Automatic window-change detection to refresh `[1..48]` badges only when UI layout actually shifts.
2. **Milestone 2.2 — Stronger Brain & Multi-Step Verification**
   - Per-step post-action pixel-diff confirmation before reporting success.
   - Smart retry with automatic fallback from `click_element` to `focus_window` / keyboard shortcuts.
   - Optional OpenAI Realtime / local vLLM / Ollama tool-calling presets.
3. **Milestone 2.3 — Smoother Visual Experience**
   - Smooth Bézier micro-arc cursor paths with velocity-coupled comet glow.
   - Live speech waveform bar inside the floating HUD header.
   - One-click workflow replay drawer inside the HUD.
4. **Milestone 2.4 — Upstream Freefall Parity**
   - Keep `upstream` pointing at `walidboulanouar/freefall` so future official Windows upgrades can be inspected and merged cleanly.
