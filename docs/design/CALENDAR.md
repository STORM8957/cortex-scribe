# Calendar (design ideas, not built yet)

Status (December 2026): Kawi asked to build the calendar first while the testers try 0.39. These four ideas were shown to him; **he hasn't picked yet**. Ask him the open questions at the end before building.

Pictures (example data, dark theme, red accent), drawn from `calendar/mockups.html` with `node docs/design/calendar/render.cjs`:
- `calendar/1_week.png`: the Week view on the computer
- `calendar/2_month.png`: the Month view
- `calendar/3_phone_today_and_add.png`: the phone's Today list and the quick-add sheet
- `calendar/4_timetable_setup.png`: typing the timetable once

This builds on `PROJECTS.md` (data, the planner, the coach) and `SUBJECTS.md` (grades and planned tests).

## The four ideas

### 1. Week view (main screen on the computer)
- The **timetable** as coloured blocks. You type it once and it repeats weekly. Each block takes its notebook's colour (Bio red, Mathe blue…) and shows the room.
- **Tests** are solid red blocks with a TEST tag. They come from Subjects (`grades_<nb>.planned`) and aren't copied.
- **Deadlines** from task projects show as a ⚑ flag in an all-day row at the top.
- **Study sessions** are dashed boxes. Sessions the coach added carry a ✦, and you can move or remove them.
- **Your own events** (handball, coding club) are grey.
- A red **now line** runs across today.
- **Past lessons link to their notes**: “📄 2 · 🎙 38 min” means 2 pages and a 38-minute recording made during that lesson. Clicking it opens them, so “what did we do in Bio on Monday?” is one click. A page or recording belongs to a lesson by its subject notebook plus its creation time.
- **Right column:**
  - The next test: a countdown, readiness overall and per topic, **Plan it for me** and **Study project**.
  - **Coming up:** deadlines, later tests, holidays.
- **Quick add** box at the top: “Bio test Fri 8:20”, “Handball Sat 10–11:30”. It is read by rules, without AI, in English and German.
- Day / Week / Month tabs, ‹ Today ›.

### 2. Month view
- **Tests** are red chips, deadlines have a ⚑, and a coloured dot appears per subject that has lessons that day.
- **Busy days** are slightly darker (lesson hours plus sessions), with the words light / normal / busy.
- **Holidays** are striped, and their lessons are hidden.
- **Clicking a day** shows its plan on the right. After a test, the app asks for the grade (`SUBJECTS.md`).
- A small **This month** card: study time, sessions done, tests.

### 3. Phone: Today and quick add
- **A date strip** with one dot per day in the colour of the most important thing that day.
- **The Now card** for the lesson in progress, with a progress bar and two buttons:
  - **Today's page:** a new page in that subject's notebook, titled with the date.
  - **Record:** sound recording, `41_audio.js`.
- **Free time** shows as a dashed gap with one suggested short session and **Start**. Start opens Learn on that topic.
- **The add sheet:** type “mathe test fri 18 8:20”; the app picks the kind (Class / Test / Deadline / Study / Event), the subject, the date and the time. You choose topics from the notebook's pages and a grade goal. A toggle sets **Plan study sessions for me**, then **Add test**.

### 4. Timetable setup (once)
- **Lesson times:**
  - first lesson, length, short break, long break and lunch;
  - change one and the table follows.
- **Filling the table:**
  - a lesson grid, Mon–Fri (Sat optional);
  - click an empty box to pick a subject from the notebooks (or **New subject…**) and type a room;
  - ticks for **Only in week A** and **Double lesson**.
- **Week A / Week B** for schools that alternate.
- **Holidays and days off:** each hides lessons in its range.
- **Days at work** for apprentices: they show as “Work” and stay free of study sessions.
- **Import from your school (.ics)**: Untis, schulNetz and Google Calendar can export `.ics`.

## Proposed first build (if Kawi agrees)
- **Views:** Week, Month and Day, plus the timetable setup with bell times, A/B weeks and holidays.
- **Quick add** without AI (English and German).
- **Adding things:** tests (saved in the subject as `grades_<nb>.planned`, so Subjects finds them later), deadlines and your own events.
- **Lessons:** past lessons link to the pages and recordings made in them. The **Now** lesson has *Today's page* and *Record*.
- **Home's Calendar card** shows the real week instead of the preview.
- **Later:**
  - Readiness numbers need Learn to write `learnlog` / `mastery_<nb>`.
  - Study sessions, **Plan it for me** and the coach need projects (`PROJECTS.md` build order 2, 5, 6).
  - Until then those places show “coming soon” or stay empty.
  - The `.ics` import and the phone Today layout can come in the same round or the next.

## Data (from `PROJECTS.md`, plus what the setup needs)
- **`cal`:** only what is typed into the calendar.
  ```
  { events: [{ id, title, start, end, kind: 'class'|'event'|'deadline', subject: nbId|null, room, repeat: { weekly: true, week: 'A'|'B'|null, until } }],
    bells: { first: '07:50', len: 45, short: 5, breaks: [{ after: 2, mins: 20 }, { after: 5, mins: 50 }] },
    days: [1,2,3,4,5], work: [], weeks: { ab: false, aStart: '2026-08-17' },
    off: [{ id, title, from, to }] }
  ```
  Tests aren't stored here: they live in `grades_<nb>.planned` (`{ id, date, title, weight, topic, page }`, see `SUBJECTS.md`), and adding a test in the calendar writes there. Task deadlines and plan sessions stay in `proj_<id>` and are only shown.
- **Store:** through the `Store` platform layer (never `caps.*` or `Desk` directly). Data read back can be frozen, so `deep()` copy it (CLAUDE.md rules).

## Where the code would go
- A new module, e.g. `src/58_calendar.js` (add it to `src/ORDER.txt` after `57_bledit.js`). It replaces `renderCalendarPreview()` in `src/47_sections.js` and the calendar part of the Home preview. The section is `['calendar','Calendar','cal',1]` in `SECTIONS`.
- Styles go in `src/01b_css_sx.html`, reusing the `sx-*` classes and the subject colour tokens (`--c-blue`, `--c-violet`, `--c-teal`, `--c-amber`, and their `-soft` versions).
- A new test (e.g. `tests/test39.py`) covering:
  - typing the timetable, quick add (EN/DE), a test landing in `grades_<nb>.planned`;
  - holidays hiding lessons, A/B weeks;
  - a lesson linking its pages;
  - surviving a reload;
  - export/backup including `cal`.
- Update ARCHITECTURE.md (module table, data shapes, the export format if `cal` joins the backup).

## Open questions for Kawi
1. Which should open first on the computer: the **Week** view or a **Today** list like the phone?
2. Does his school have **A/B weeks**, 45-minute lessons, or **work days** (apprenticeship)?
3. Does his school give the timetable as a **file or link** (Untis, schulNetz…)? If yes, the `.ics` import is worth building early.
4. Should the coach's study sessions appear **by themselves**, or only after **Plan it for me**?
