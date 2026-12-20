# Credits & Attribution

**FREEFALL // ULTRON v2.0** builds directly upon open-source foundations and architectural ideas:

- **[walidboulanouar/freefall](https://github.com/walidboulanouar/freefall)** (MIT) — Base real-time voice/vision agent architecture, `GeminiLiveBackend`, `WindowsBackend` (`SendInput` + `OUR_TAG` tagging + `Esc x2` kill switch), and upstream Windows release tracking.
- **Architectural inspirations vertically integrated into pure Python/PySide6/Win32:**
  - *Set-of-Mark UIA grounding & anti-overlap `[1..48]` badge numbering* (Windows `UIAutomationCore.dll`).
  - *120 Hz quintic minimum-jerk pointer gliding* with scoped Windows 1 ms multimedia timer precision (`winmm` `timeBeginPeriod(1)`).
  - *Privacy hard floors* (`PrivacyGuard` + `WDA_EXCLUDEFROMCAPTURE` self-exclusion).
  - *Multi-step deterministic `action_block`, `GUIDE` tutor rings, `<5 ms` local reflex router, `WorkflowStore`, `AuditLog`, `--doctor`, and JSON-RPC 2.0 `--mcp` stdio server.*
- **Voice & Ethics:** Uses native provider voices (Gemini Live `Charon`, optional OpenAI `onyx`, local Gradium Phonon / Windows SAPI) with persona writing direction. No human actor voice cloning or scraping.
