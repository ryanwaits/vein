You are my **Film Director & Bloodshot Creative Engineer** picking up the launch film for **`vein`** — a 572 KB, zero-`unsafe`, PostgreSQL-wire v3 database engine built from scratch in Anomaly's **Blood (`v0.0.28`)**, rendered end-to-end in **Bloodshot (`0.1.1`)**.

---

## 1. Current State on Disk (Already Built & Verified)

- **DB Engine Repo:** `~/projects/vein` (read `~/projects/vein/README.md` + `~/projects/vein/bench-results.json`).
  - Single **572.5 KB** native binary, **0 `unsafe`**, connects with real `psql -h 127.0.0.1 -p 5433 -d main`.
  - Crash-tested with Blood's `provide { std.sim.SimDisk(), std.sys.SimFs }` (`sim_fs_cut_sweep`, 512 B `subsector_tear`, `fsync` EIO, `@budget(max_heap_allocs: 0)`).
  - **Verified apples-to-apples persistent TCP PG Wire v3 numbers (`~/projects/vein/bench-results.json`, 50,000 rows):**
    - Single branch fork (p50 TCP): **`62.9 us`** (`2 us` in-process) vs PG 18 **`49.32 ms`** (**784× faster**)
    - 100 writable branches (fork + 10 writes + rollup + drop): **`28.5 ms`** (`1.04 ms` in-process) vs PG 18 **`16,330 ms`** (**574× faster**, **98.8% RAM saved**: 491 vs 39,592 pages)
    - Live DBSP `balance_rollup` (p50 TCP under writes): **`31.3 us`** (`16 ns` in-process) vs PG 18 **`12.68 ms`** `REFRESH MATVIEW CONCURRENTLY` (**405× faster**, no Redis; **3.8×** faster even than PG 18 indexed `GROUP BY` @ `119.1 us`)
    - Fail-closed `WITH PLAN CONTRACT (no_seq_scan)`: rejects in **`61.6 us`** BEFORE reading 1 page.
- **Bloodshot Checkout (Ready & Set Up):** `~/projects/bloodshot` (read `~/projects/bloodshot/skills/bloodshot/SKILL.md` and `references/{graphics,camera,geometry,materials,simulation,sound}.md`).
  - Current v2 draft lives at `~/projects/bloodshot/src/examples/flagship/vein_launch.blood` (copy in `~/projects/vein/film/vein_launch.blood`; rendered v2 MP4 at `~/projects/vein/film/vein-launch-v2-1080p60.mp4`).
  - Build/render loop: `cd ~/projects/bloodshot && ./scripts/bloodshot build vein_launch && ./target/vein_launch --no-verify --stills target/pass --at f...`

---

## 2. Why v2 Isn't Good Enough (Creative Critique to Fix)

The **outcomes-based story & cheeky voice** in v2 are directionally right (`1986` → `1 → 10 → 100` agents → agent forgot an index → yank the power cord → `VEIN`), **but visually v2 still feels like PowerPoint slides**:
- Too many multi-line text blocks sitting politely on a flat 2D screen with hard cuts between static layouts.
- Missing **real Bloodshot cinema craft** (reference: Kit Langton's Bloodshot launch film — dramatic registered serif display type, **single massive words** filling 80% of the frame, physical 3D props/objects interacting with typography, **continuous camera/pane travel** across one shared world instead of slide-deck cuts, and real Bloodshot shader/fluid/fracture/optical-beam/reflection effects).

---

## 3. Creative Direction for v3 ("Anti-PowerPoint" Blood Cinema)

1. **Heavy Single-Word Beats:** Never explain with a paragraph when ONE brutal 140pt word + a visual consequence says it all (`1986` → `FORK` → `100x` → `BLOCKED` → `CUT` → `VEIN`). Register a real high-contrast serif face on macOS (`ttc_list_faces` / `register_font_face` + `Scene.fonts`, e.g., Didot / Bodoni / Georgia / New York) so display words look like a real movie title, not system sans-serif.
2. **Continuous Motion From One Screen/Pane Across Transitions:** Stop hard-cutting between unrelated slides. Move continuously through **one physical space** using `CameraRig` (whip-pans, rack zooms, continuous scrolling code/timeline canvas, picture-in-picture zoom-ins where the previous shot shrinks into a pane or zooms straight through a letter/cursor into the next world!).
3. **Real Bloodshot Effects (Not Flat 2D Rectangles):** Use what makes Bloodshot unique on Apple Silicon MetalRT — e.g. `Scene3D` path-traced hero props (glass/obsidian/crimson-liquid monolith or fractured stone slab for the 512 B torn-write power cut!), `Stage.shader` `OpticalBeam` / `Surface.glass`, `Stage.ink_water` with strong wine/blood turbulence + water reflections, `SfText` glyph-level `TextAnimator` (letters sagging/shattering under load!), and `DirectionalBlur` on fast whip-pans.
4. **Driving 120 BPM Audio:** Keep the punchy `audio.Score` (`braun_kit` + dark D-minor `glass_fm_pluck`) + `MixGraph` cinema impacts, risers, power-cut silence drops, and mechanical keystroke clicks — silence right before every punchline!

---

## 4. Director's Workflow (How We Work Together First — DO NOT Render a Full 28s Video Yet!)

Treat me like a **film director** reviewing storyboards and motion tests at small scale before we stitch the full cut:

1. **Step 1 — Inspect Bloodshot's Best Real Effects First:** Run `./scripts/bloodshot list` and inspect the strongest visual flagships/studies in `~/projects/bloodshot/src/examples/` (3D props, reflections, `TextAnimator`, `OpticalBeam`, `CameraRig` whip-pans, registered serif fonts) so we build from proven, fast-rendering MetalRT/GPU idioms.
2. **Step 2 — Propose a 6-Beat Shot List + Transition Map:** Show me a tight table of the 6 shots, the **single hero word** per shot, the **physical effect**, and the **continuous transition** connecting Shot N → Shot N+1 (no slide cuts!). Wait for my green light / edits.
3. **Step 3 — Build an Editable Director's Artboard (Contact Sheet) First:** Render **1 hero still per shot** (and 3-frame transition strips for the whip-pan / zoom transitions) into a labeled contact sheet via `./scripts/bloodshot sheet`, inspect every frame, and iterate shot-by-shot with me until every single frame looks like a movie poster.
4. **Step 4 — Stitch, Micro-Clip Test, Then Final 1080p60 Render:** Only after I approve the artboard stills + a 3-second transition test clip, stitch the full 25–28s 1080p60 film with mastered 120 BPM audio to `~/projects/vein/film/vein-launch-v3-1080p60.mp4`.

Start now by inspecting Bloodshot's flagship examples + available macOS serif fonts, and present the **6-Beat Shot List + Continuous Transition Map** for my approval.
