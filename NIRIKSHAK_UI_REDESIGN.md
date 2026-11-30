# NIRIKSHAK — Premium UI Redesign Spec ("Analyst Cockpit")

> **For Claude Code.** Save this as `NIRIKSHAK_UI_REDESIGN.md` in the repo root and commit it.
> Work in 2 parts:
> - **Part 1:** the theme system, shell, Home, Alerts and Review Queue. Then **stop** and save screenshots for my review.
> - **Part 2:** all the remaining screens, after I approve Part 1.
>
> All global rules still apply: tests green, commit + push per part, honesty texts kept (restyled, never removed), no QtWebEngine, every DB/network call in workers.

---

## 1. Design idea

**"Night observatory for markets."** Deep ink-navy surfaces, calm and quiet, with colour used **only to carry meaning**. The screen should pull the analyst toward the next thing to look at, and make every verdict feel like it teaches the AI something (because it does).

Three rules:
1. **Colour = meaning.**
   - **Teal** is for interaction.
   - **Champagne gold** is for anything the AI learned.
   - **Severity colours** are used only for severity.
   - Everything else stays neutral.
2. **Numbers are the heroes.** Use large tabular figures, with the units muted.
3. **Every empty screen tells you what to do next.** No blank charts and no axes with nothing on them.

---

## 2. Colour tokens (dark theme)

Put these in a new `desktop/theme.py` as the single source of truth. Generate the QSS from these tokens. **No hex colour may appear anywhere else in `desktop/`**, and a test must check that.

### Surfaces
| Token | Hex | Use |
|---|---|---|
| `bg.app` | `#0A0E16` | window background |
| `bg.sidebar` | `#0D121C` | sidebar, top bar |
| `bg.card` | `#121927` | cards, panels, tables |
| `bg.raised` | `#182133` | hover, inputs, popovers |
| `bg.selected` | `#16303A` | selected row / active nav (teal-tinted) |
| `border.default` | `#22304A` | card and input borders (1 px) |
| `border.subtle` | `#1A2436` | table row dividers |

### Text
| Token | Hex | Use |
|---|---|---|
| `text.primary` | `#E7ECF4` | main text, numbers |
| `text.secondary` | `#9DA9BF` | labels, column headers |
| `text.muted` | `#66728A` | units, hints, timestamps |
| `text.inverse` | `#0A0E16` | text on teal/gold buttons |

### Brand and meaning
| Token | Hex | Use |
|---|---|---|
| `accent.teal` | `#2EC4B6` | primary buttons, active nav bar, focus ring, links, selected-row edge |
| `accent.teal.hover` | `#45D6C8` | |
| `accent.teal.pressed` | `#22A094` | |
| `ai.gold` | `#C9A86A` | **AI only**: AI probability, "AI learned", KB versions, AI readiness, verdict feedback |
| `ai.gold.soft` | `#C9A86A` at 14% alpha | AI card backgrounds |
| `info.blue` | `#5B9CFF` | info banners, neutral chart series |

### Severity (always shown as a pill with a text label, never colour alone)
| Token | Hex | Pill background |
|---|---|---|
| `sev.critical` | `#F0506E` | same colour at 16% alpha |
| `sev.high` | `#F5873B` | 16% alpha |
| `sev.medium` | `#F2C94C` | 16% alpha |
| `sev.low` | `#56CCF2` | 16% alpha |

### Market direction
| Token | Hex |
|---|---|
| `mkt.up` | `#34D399` |
| `mkt.down` | `#F87171` |

### Chart series (in this order)
`#2EC4B6` teal · `#5B9CFF` blue · `#A78BFA` violet · `#C9A86A` gold (AI series only) · `#F472B6` pink · `#4B5873` baseline grey.
- **Baseline bands:** teal at 12% alpha.
- **Grid lines:** `#22304A` at 40% alpha.

**Contrast:** all text tokens on `bg.card` must be at least 4.5:1, and muted text at least 3:1. Add `tools/check_contrast.py` and a test for it.

---

## 3. Typography

- **UI font: Inter.** **Numbers: JetBrains Mono.** Both are SIL OFL licensed. Bundle them in `desktop/resources/fonts/` with their licence files, load them with `QFontDatabase`, and fall back to Segoe UI / Consolas.
- **Scale:**
  | Role | Font | Size | Weight |
  |---|---|---|---|
  | Page title | Inter | 22 | 600 |
  | Section label | Inter | 11 | 600, UPPERCASE, letter-spacing 0.08em, `text.muted` |
  | Body | Inter | 13 | 400 |
  | Table | Inter | 12.5 | 400; numbers in JetBrains Mono 12.5, right-aligned |
  | KPI number | JetBrains Mono | 28 | 600 |
  | KPI unit/delta | Inter | 12 | 500, muted |
- Use tabular numbers everywhere, and keep the decimal places for one column the same.

---

## 4. Spacing, shape, motion
- 8-pt grid. Card padding 16. Gaps 12 (inside a section) and 20 (between sections).
- Radius: cards 12, buttons and inputs 8, pills fully rounded.
- No drop shadows. Elevation comes from the lighter surface plus a 1 px border.
- **Motion:**
  - page switch: a 140 ms opacity fade
  - hover: 120 ms colour transition
  - progress bars ease
  - add a "Reduce motion" setting that turns all of it off
- Focus ring: 2 px `accent.teal`, visible on keyboard navigation.

---

## 5. App shell

### Sidebar (232 px, collapsible to a 64 px icon rail with Ctrl+B)
Group the screens with section labels:
- **MONITOR:** Home · Watchlist · Alerts · Daily Briefing
- **INVESTIGATE:** Review Queue · Instruments · Normality · Near-misses · Emerging Patterns
- **AI (gold section label):** AI Health · AI Knowledge · Model Lab · Threshold Proposals
- **DATA & SYSTEM:** Sources · Detectors · Backtest · SEBI Import · Audit · System

The details:
- **Icons:** Lucide SVG icons (ISC licence), bundled, recoloured at runtime: secondary text when idle, teal when active.
- **Active item:** `bg.selected` with a 3 px teal bar on the left edge.
- **Badges:** pill counts (Alerts open, Review Queue pending) in a teal outline; red only if there are critical alerts.
- **Logo block at the top:** "NIRIKSHAK" in Inter 600 with letter-spacing 0.12em, and a small gold dot (AI) beside it.

### Top bar (56 px)
- Left: page title, plus a short breadcrumb for detail views.
- Centre: a **command palette** search (Ctrl+K). It jumps to any screen, symbol or alert, and runs actions ("Run daily cycle", "Start scheduler", "Scan now").
- Right, as chips:
  - `● NSE OPEN 10:56 IST` (green dot when open, grey when closed, amber in pre-open)
  - `LIVE` (teal) or `DEMO` (amber)
  - `Fyers ✓` / `Fyers ✕` (click to log in)
  - `Scheduler ▶ / ■`

### Status bar
Make it slimmer (24 px, muted text): DB path, last scan, scan lease. Move the actions into the top-bar chips.

---

## 6. Shared components (build once in `desktop/widgets/`)
1. **`KpiTile`:** label, big number, unit, delta vs yesterday (▲/▼ in `mkt` colours), and a 7-day sparkline. Clicking it opens the related screen.
2. **`SeverityPill`**, **`SourcePill`** (live / eod_daily / synthetic, with synthetic in a dashed outline), **`AiChip`** (gold).
3. **`DataTable`:**
   - row height 36, sticky header, `text.secondary` headers
   - subtle zebra (`bg.card` / 2% lighter), hover = `bg.raised`
   - selected row = `bg.selected` with a 2 px teal left edge
   - numbers right-aligned in mono
   - an inline mini-bar for score columns (0–1 shown as a thin teal bar behind the number)
   - every table has a built-in empty state
4. **`EmptyState`:** an icon, one sentence, and one action button. Examples:
   - "No daily cycle yet." → **Run daily cycle**
   - "AI not trained for this pattern yet: 3 of 30 verdicts." → **Open Review Queue**
5. **`InfoBanner`:** for honesty disclaimers. Subtle `info.blue` 10% background, an ⓘ icon, readable 12.5 px text. **The disclaimer text stays the same; only the styling changes.**
6. **`EvidenceChart`** (pyqtgraph):
   - 60 trading days of price, with volume underneath
   - teal baseline band, a vertical marker on the event date, an optional peer-median line
   - a crosshair with a hover readout (date, close, volume, z vs baseline)
   - fixed sensible axis ranges, and an EmptyState instead of empty axes
7. **`ProgressRing` / `ProgressBar`:** gold when it measures AI readiness, teal for anything else.
8. **`Toast`:** bottom-right, 3 s. In gold for AI feedback, e.g. *"Verdict saved. AI for volume_spike: 9 of 30 verdicts."*

Theme pyqtgraph globally: transparent background, `text.muted` axes, grid at 15% alpha, antialiasing on, Inter axis labels.

---

## 7. Screens: Part 1 (build these, then stop)

### 7.1 Home → "Analyst Cockpit"
1. **Header line:** "Monday, 30 Nov 2026 · NSE open · Market regime: calm", followed by a primary teal button **"Start review (12)"**.
2. **5 KPI tiles:** Open alerts (with a severity mix micro-bar) · Reviewed today / target (target in settings, default 20) · **AI readiness** (gold: "2 of 9 patterns active", ring) · Last scan (time + duration) · Data freshness (latest end-of-day day stored, with gate status).
3. **"Analyst focus" panel (left, 60% width):** the top 5 cases by case priority, shown as cards, not table rows. Each card has:
   - symbol (large), pattern pill, severity pill
   - a one-line "why" (the strongest reason)
   - a tiny 20-day sparkline
   - an **Open** button
4. **Right column:** scan activity (bar chart of the last 20 scans: detections vs new alerts) and "AI learning" (gold: verdicts per pattern toward 30, as horizontal progress bars).
5. **Bottom:** the honesty banner.

### 7.2 Alerts
- Filter bar as chips (Pattern · Severity · Status · Source) plus search. Keep the active filters visible as removable chips.
- Table on the left (40%). **The detail panel on the right becomes an investigation page:**
  1. **Header:** symbol (22 px), company name if known, pills (pattern, severity, source, "seen 3×"), event date.
  2. **EvidenceChart** around the event date.
  3. **"Why it was flagged" card:** the explanation, with key numbers highlighted in mono and teal (e.g. **3.2×** baseline, **+6.08%**).
  4. **"Compared with peers":** a small table of this stock vs its peer-group median for volume z, return z and delivery z.
  5. **AI card (gold):** the probability if active, otherwise a readiness bar ("AI not trained yet: 4 of 30 verdicts for this pattern"), plus similar past cases as clickable chips.
  6. **Status history** as a vertical timeline.
  7. **Sticky action bar** at the bottom: Mark under investigation · Close… · Generate draft SAR · Escalate… with keyboard hints. Disabled buttons get a tooltip explaining why.

### 7.3 Review Queue → focus mode
- **One case at a time, big:** the same investigation layout as Alerts, filling the main area. A compact list of the remaining cases is collapsible on the left.
- **Top progress bar:** "Today: 8 of 20 reviewed", in teal.
- **Large verdict buttons:** `1  Confirmed manipulation` · `2  False positive` · `3  Inconclusive`. Plus `J/K` for next/previous, `N` to focus the notes field, and `S` to skip.
- **After every verdict:** a gold toast with the AI progress for that pattern, and the next case slides in (140 ms).
- When the queue is empty, show an EmptyState with a summary for the day: "You reviewed 20 cases. AI patterns active: 3 of 9." Plus a button to open AI Health.
- Ordering toggle (uncertain-first / urgent-first) as a segmented control in the header.

**When Part 1 is done:** render every Part-1 screen with demo data at 1920×1080 and 1366×768 into `docs/screens/part1/*.png`. Commit them, and **stop**.

---

## 8. Screens: Part 2 (after my approval)
Apply the same components everywhere:
- **Watchlist:** quote table with LTP flashing teal/red for 400 ms on change, a change % pill in `mkt` colours, and an intraday sparkline column.
- **Daily Briefing:** a "today's story" header (regime, data quality, model promoted or kept with the reason), the ranked case list as cards (top 20), and a gold "Model update" card.
- **Instruments:** master–detail, with an EvidenceChart in the detail.
- **Normality:** large EvidenceChart with baseline band, a peer-group panel, and a residual table with z values as diverging mini-bars.
- **Near-misses:** each row shows a "share of threshold" bar (70–100%).
- **Emerging Patterns:** cluster cards with a common-profile radar or bar chart, and a members list.
- **AI Health / AI Knowledge / Model Lab / Threshold Proposals:** gold section accents, KB timeline as a vertical timeline, champion vs challenger as two-line charts, and proposals as cards with an evidence summary and Approve/Reject.
- **Sources / Detectors / Backtest / SEBI Import / Audit / System:** cards plus DataTable, with status shown as dot + text (green ok, amber degraded, grey not integrated).

Then render all screens into `docs/screens/part2/` and commit.

---

## 9. Tests
- `test_theme_tokens.py`:
  - no hex colours outside `theme.py`
  - every token is used at least once (no dead tokens)
  - contrast check passes
- `test_desktop_honesty.py` keeps passing, and all disclaimer texts are still present after the restyle.
- pytest-qt smoke tests: every screen opens, the empty states render with their action button, Ctrl+K opens the palette, and the Review Queue's keyboard shortcuts write verdicts (in a throwaway DB).
- Performance: switching screens takes < 150 ms with demo data. Log the measured times.
