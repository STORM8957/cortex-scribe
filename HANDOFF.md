# Handoff: Cortex Scribe, for the next Claude

Written 15 December 2026 by the Claude that worked on Cortex Scribe from November to December 2026 (versions 0.37 to 0.39 and the Blender link). Everything you need to carry on is in this folder. Read in this order:

1. **This file:** who, where things are, how to build, test, release and publish, and what's next.
2. **`CLAUDE.md`:** the project rules and the full history. Claude Code loads it by itself; in a chat, read it yourself. Its rules are binding.
3. **`ARCHITECTURE.md`:** modules, platform layer, data model, export format, the desktop app (2b), the phone pad (2d), the Word link (2e), the Blender link (2f).
4. **`docs/design/CALENDAR.md`:** the task in progress (with pictures in `docs/design/calendar/`).
5. When needed:
   - `docs/ROADMAP.md`
   - `docs/AI.md` (every AI task)
   - `docs/design/PROJECTS.md` and `docs/design/SUBJECTS.md` (the study loop the calendar belongs to)

## 1. Who you work with
- **Kawi (GitHub: STORM8957)**, a student. Cortex Scribe is his study notebook app, and classmates test it.
- **Writing to him:**
  - He writes in English, sometimes German, often quickly with typos. Answer in **plain English without jargon**.
  - Say what he will *see* or *do*, not how the code works.
  - Short steps. He likes **pictures for design questions**: mockups drawn in the app's own style, screenshotted with Playwright at deviceScaleFactor 2.
- **Ask him** when a choice is his (what it should look like, what comes first). Don't ask about things you can check yourself.
- **Privacy:** in code, docs, commits and anything public, he is only “Kawi (STORM8957)”. Never write his full name, city or email anywhere.
- **He does not want:** anything deceptive, and no “IP grabber” (that was asked for once and refused).

## 2. The copies of the app
| What | Where | State |
|---|---|---|
| **Main copy** (all work happens here) | branch `blender-link` on https://github.com/STORM8957/cortex-scribe | this folder |
| **Testers' version** | branch `app-v0.39` → GitHub release **v0.39.0** (Windows x64 and ARM64 installers, Mac universal `.dmg`, Linux AppImage and `.deb`) | released 5 Dec 2026, testers are using it now |
| Older releases | `app-v0.35` … `app-v0.38`, tags `v0.35.0` … `v0.38.0` | v0.36.0 is still on the Releases page; Kawi was told he can delete it himself |
| `main` | only the “Initial commit” | not used |
| **Online version** | the Claude artifact https://claude.ai/artifact/AY4ibHNpV7EB3Kyptp6xsR | version 39, the same build as 0.39.0 |
| **Browser version** | `inkling.html` (the built file), opened in a browser | he gets it with each web update |

From 0.38 on, the testers get exactly the main copy (coming sections shown with “new”, `PREVIEWS_DEFAULT = true`). The version number in the main copy matches the last release (0.39.0).

**What you may do without asking each time** (Kawi set this up over many rounds):
- Commit and push to `blender-link` when a round of work is done and tested, or when he asks to put it on GitHub.

**Only when he says so:**
- A **release for testers** (“give it to the testers”).
- Updating the **online version** (“give me the web version”).

## 3. Set up a machine (once)
```bash
npm install                                  # three.js for test4, the Tauri CLI
pip install -r requirements.txt              # Playwright for Python
python3 -m playwright install chromium       # skip if Chromium is already installed (Claude cloud sessions have it)
```
Not in the zip, so make them again:
- `node_modules` (`npm install`)
- `src-tauri/target` (the Rust build, about 3 GB)
- `dist/`

The desktop app needs Rust: `npm run app` (dev) or `npm run app:build` (installer).

**Optional, for the Blender tests:**
- On a Linux cloud machine, test38 needs the real Blender UI and a pretend screen:
  ```bash
  apt-get install -y blender libgl1-mesa-dri mesa-utils xvfb   # Blender 4.0.2 on Ubuntu 24.04
  ```
- test35 needs Blender 5.3 as a Python module (Python 3.13):
  ```bash
  uv venv bpyenv --python 3.13 && VIRTUAL_ENV=$PWD/bpyenv uv pip install bpy==5.3.0
  CS_BPY_PYTHON=$PWD/bpyenv/bin/python python3 tests/test35.py
  ```
- Without these, both tests print SKIPPED. That isn't a failure.

## 4. Build and test
- **Build:** `sh build.sh` (or `node scripts/build.mjs`). It joins `src/` in the order of `src/ORDER.txt` into `inkling.html`.
  - All modules share one scope, and the order matters.
  - The build also embeds the Blender add-on (`blender-addon/cortex_scribe_link/`) through the `@@BLENDER_ADDON_PY@@` / `@@BLENDER_ADDON_TOML@@` markers.
  - That step needs Node. Until 15 December, `sh build.sh` skipped it and left the app's add-on download empty; it now runs `scripts/build.mjs`. If `git diff inkling.html` shows `'@@BLENDER_ADDON_PY@@'`, the build ran without Node.
- **Tests:** `sh tests/run_all.sh` runs all of them (it takes a while). Run one with `python3 tests/test12.py`.
  - They run the built file in Chromium with stand-ins: a pretend Claude (`mock3d.js`, `mock_lang.js`, `mockprod.js`), a pretend desktop app (`mock_desk.js`), a pretend Word (`mock_office.js`) and a pretend 3D engine (`fake_three.js`).
  - After every change: build, run the tests that touch it, and run the whole suite before finishing.
- **Extra checks for some areas:**
  - **Word link:** `node tests/wordsync_unit.mjs`, test28, test31, test37.
  - **Rust:** in `src-tauri/`, run `cargo test --lib wordrelay`.
  - **Rust dependencies:** after changing them, both of these must print nothing:
    `cargo tree --target aarch64-pc-windows-msvc -i ring` and `cargo tree --target x86_64-pc-windows-msvc -i ring`.
    Kawi's ARM laptop can't build `ring`.
- **Known flaky:**
  - **test35:** in about 1 run in 5 the test browser loses its localStorage after a reload (CLAUDE.md “Honest gaps”). This is unsolved.
  - **test37:** failed once under heavy load and was made sturdier.
  - Run a failing test alone before hunting a bug.

## 5. Recipes

### Release for testers (only when Kawi asks)
Example: 0.40.0.
1. On `blender-link`:
   - Set `"version": "0.40.0"` in `package.json` and `src-tauri/tauri.conf.json` (the only two places).
   - Write the version note in CLAUDE.md (“Version 40 (testers, …)”).
   - Build, run the full suite, commit, and `git push -u origin blender-link`.
2. Make the release branch from the previous one, with exactly the main copy's files:
   ```bash
   git fetch origin app-v0.39:refs/remotes/origin/app-v0.39
   git checkout -b app-v0.40 origin/app-v0.39
   git read-tree -u --reset blender-link        # the files of the main copy, as one commit on top
   git commit -m "Cortex Scribe 0.40.0: <what's new, in plain words>"
   git push -u origin app-v0.40
   git checkout blender-link
   ```
3. Pushing an `app-v*` branch starts the workflow **Build the app** (`.github/workflows/release.yml`). It builds the installers and makes the release `v0.40.0` with 5 files.
   - Check it with `gh api repos/STORM8957/cortex-scribe/actions/runs --jq '.workflow_runs[0] | .status, .conclusion'`.
   - Then check `gh api repos/STORM8957/cortex-scribe/releases --jq '.[0].tag_name'`.
   - In Claude Code cloud sessions, `gh release list` and other GraphQL commands are blocked, so use `gh api` (REST).
4. Give Kawi a short plain-words note for his testers: what's new, and whether they must install anything by hand (e.g. a new Blender add-on).

### Update the online version (only when Kawi asks)
- It is a Claude artifact owned by Kawi's account. Only a Claude with the Artifact tool in his account can update it.
- First **read the live version** (Artifact `read` on the URL above, all of it). Then publish the freshly built `inkling.html` to the **same URL**, so the link stays the same.
- Send him `inkling.html` too (the browser version), and update the “Online version” line in CLAUDE.md.
- Inside Claude:
  - The Blender and Word links show, but only work in the desktop app and the browser version.
  - Sound recording may be blocked, because Claude pages can't declare the microphone.

### Hand Kawi a zip
After a round, he sometimes wants the whole project as a zip. Make it from a clean clone, without `node_modules`, `src-tauri/target` and `dist`.

## 6. Where we are (15 December 2026)
- **The testers are trying 0.39.0.** Collect what breaks or annoys them; fixing that comes before new features (CLAUDE.md priorities).
- **Current task: the calendar.** Kawi said: “my testers are currently testing, let's try and build the calendar thing first, give me ideas on how it would look like.”
  - I showed him four mockups (`docs/design/calendar/1_week.png`, `2_month.png`, `3_phone_today_and_add.png`, `4_timetable_setup.png`), the proposed first build and four questions. Everything is written down in `docs/design/CALENDAR.md`.
  - **He hasn't answered yet.** Next: get his choice and answers, then build the first version as proposed (new module `src/58_calendar.js`, replacing `renderCalendarPreview()` in `src/47_sections.js`).
  - Then a test, ARCHITECTURE.md and CLAUDE.md updates, commit and push.
  - To change the mockups: edit `docs/design/calendar/mockups.html` and run `node docs/design/calendar/render.cjs`.
- **The study loop around the calendar:**
  - The sections Home, Subjects & grades, Task projects, Study projects and Coding logbook are **previews with example data** (`src/47_sections.js`, shown with “new”).
  - The agreed build order is in `docs/design/PROJECTS.md`: 1 Calendar, 2 Projects, 3 Subjects & grades, 4 Learn writes scores, 5 “Plan it for me”, 6 the coach, 7 the Home page.

## 7. What's left (the list Kawi got on 6 December)
1. **Only Kawi or his testers can do these (no code):**
   - Try the Word link's **Set up Word** in the installed app on a real Windows PC. It has never run on one.
   - Try the Blender link with Blender open on a real graphics card (Edit Mode, panels, menus).
   - Try the phone pad on a real phone (home or school Wi-Fi).
   - Connect a real AI key (Gemini's free tier is easiest).
   - Collect what annoys the testers.
2. **Reliability (his priority 1):**
   - The browser-version storage mystery (above). Find it before anyone keeps real notes in the browser version; the desktop app is safe because it saves files.
   - Sync between devices doesn't exist yet.
   - Real phone and tablet tests.
3. **New things, in the agreed order:**
   - The study loop (calendar first, now).
   - Imports: OneNote, Goodnotes, Word `.docx`.
   - Word link leftovers: merged cells, tables across pages, paragraph borders.
   - Ideas for later: a Word-style ribbon, quizzes on 3D models (“click the mitochondrion”), 3D export for Unity.

## 8. The code in one minute
- **`src/`:** 58 parts (53 `.js` modules and 5 `.html` pieces) joined in `src/ORDER.txt` order. ARCHITECTURE.md has a table of every module.
  - **Starting points:** `11_store.js` / `11b_platform.js` / `11c_ai.js` (the platform layer: the only files that talk to the host or the AI), `16_objects.js` (objects on pages), `28b_3d.js` (3D windows).
  - **Section screens:** `47_sections.js`.
  - **Word link:** `48_wordsync.js` / `48b_wordhub.js` / `49_wordlink.js`.
  - **Blender link:** `54_blender.js`, `55_blpanels.js`, `56_winset.js` (⚙ settings of windows), `57_bledit.js` (Edit Mode, menus, add-on updates).
- **`src-tauri/`:** the desktop app (Tauri 2, Rust).
  - `src/lib.rs` holds the native commands.
  - `wordrelay.rs` is the built-in Word link (https and WebSocket with `native-tls`).
  - `padrelay.rs` is the phone pad relay.
- **`blender-addon/cortex_scribe_link/`:** Blender add-on 1.3.0 (Python). It draws each window's picture (the “portal”), rebuilds Blender's panels and menus, and handles Edit Mode. Several Blenders use ports 3480–3489.
- **Word link pieces:**
  - `word-addin/`: the Word panel.
  - `scripts/word-bridge.mjs`: the old Node bridge.
  - `scripts/pad-relay.mjs`: the phone pad relay for the browser version.
- **`tests/`:** test2 … test38 (Python + Playwright), the stand-ins, and `run_all.sh`.
- **`docs/`:** `ROADMAP.md`, `AI.md` (made by `node scripts/ai-docs.mjs`), and `design/` (pictures and plans).

**Rules you must keep (details in CLAUDE.md):**
- Every change works in all three hosts (Claude, desktop app, browser).
- Only the platform layer talks to hosts and AI.
- Every AI call names a task from `src/11d_ai_tasks.js`.
- `deep()`-copy data read from the store.
- Never break reading backup format 1.
- User-visible text says **Cortex Scribe**, but stored names stay `inkling` (storage keys, the backup marker, `inkling.html`, `Documents/Inkling`, the Tauri identifier).
- Keep ARCHITECTURE.md and CLAUDE.md up to date.
