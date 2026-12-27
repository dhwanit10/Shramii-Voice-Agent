# Design system

A light operations console for a repair company's dispatch desk. The look comes from
the job itself: uniform-shirt blue and steel grey, and visits shown as job tickets.

**The one signature:** a visit is a ticket with a folded corner in its status colour.
Everything else stays quiet. The small triangle on chips and figures is the same fold.

| File | Holds |
|---|---|
| `.streamlit/config.toml` | Everything Streamlit can theme itself |
| `ui/theme.py` | Colour tokens, labels for every code, chart style, `load_css()` |
| `ui/styles.css` | Only what the config cannot do |
| `ui/components.py` | The shared parts. Pages use these and write no HTML of their own |
| `ui/_gallery.py` | Every part with sample data. Check it after any change |

`TOKENS` in `theme.py` and the colours in `config.toml` overlap. Change both together.

## Colour

| Token | Value | Use |
|---|---|---|
| `page` | `#F2F5F8` | Page background, wells inside panels |
| `surface` | `#FFFFFF` | Panels, tickets, inputs |
| `sunken` | `#E6ECF1` | Sidebar, table header, keypad, agent bubble |
| `line`, `line-soft` | `#C9D4DC`, `#DCE4EA` | Outer borders, inner dividers |
| `ink`, `ink-2`, `ink-3` | `#12232F`, `#445865`, `#5A6C78` | Text, supporting text, quiet notes |
| `accent`, `accent-deep` | `#0B5C98`, `#064C7E` | Buttons and links, header rule and call bar |

Each tone has a dark `text`, a light `tint` and a solid `mark`:

| Tone | Text on tint | Contrast | Visit status | Decision | Other |
|---|---|---|---|---|---|
| green | `#1A7447` / `#E4F3EA` | 5.0 | Confirmed | Scheduled | Resolved, done |
| yellow | `#8A5A00` / `#FBF0D2` | 5.2 | Wants a new time | Wants a new time | Sync pending |
| teal | `#0B7285` / `#DFF2F5` | 4.8 | Rescheduled | | |
| plum | `#8A3F68` / `#F7E8F0` | 5.9 | Cancelled | Cancelled | |
| violet | `#6246B0` / `#ECE8FA` | 5.8 | Waiting list | Waiting list | |
| orange | `#B4430C` / `#FDEADF` | 4.8 | Under review | Sent to a person | High priority, pending case |
| slate | `#526572` / `#E8EDF1` | 5.1 | Not confirmed yet | No answer, wrong keys only | Low priority, skipped, free |
| ink | `#24343F` / `#DEE5EA` | 10.1 | | Do not call | |
| red | `#B3202E` / `#FCE6E8` | 5.6 | | | Urgent, failed |
| blue | `#075A97` / `#E2EFF9` | 6.2 | | | Normal priority, assigned, held, running |

- Colour never stands alone. A chip always has its label.
- Red means urgent or failed, never "cancelled". Only urgent is a solid chip.
- An unknown code shows in slate with its own name, so a new value cannot break a page.

## Type

One family, **Anek Devanagari** (SIL Open Font License), because its Latin and Hindi
letters were drawn together. The files are in `ui/static/fonts`, so nothing is fetched
from the web. They were cut down to weights 400-700, and their vertical metrics were
adjusted so text sits in the middle of buttons. Fallback: Segoe UI and Nirmala UI.

| Size | Weight | Use |
|---|---|---|
| 34 px | 600 | Figures |
| 28 px | 650 | Page title, one per page |
| 22 px | 600-700 | Customer name, keypad digits, brand |
| 18 px | 600 | Section, case and chart titles |
| 16 px | 400 or 600 | Body text |
| 14 px | 400 or 600 | Labels, chips, table headings |
| 13 px | 400 | Times and notes. Nothing smaller |

Hindi gets a line height of 1.6 automatically. Text stays under about 80 characters a line.
Use the code font for JSON only.

## Space and shape

- Spacing: 4, 8, 12, 16, 24, 32 px. Component padding may differ by a pixel or two to
  look centred.
- Radius: 3 px for tickets, chips and wells; 6 px for panels, buttons and inputs; 10-14 px
  only for the call and the keypad, because those are phone parts.
- Borders separate things. There are no shadows and no gradients.
- Content is left-aligned, at most 1360 px wide.

## Components

- **Page:** `page_header`, then any `banner`, then content under `section` headings.
- **Figures:** `kpi_row` is one ruled strip, not eight separate cards.
- **Slot board:** technicians down, time across, with a gap for lunch. White ticket is
  held, tinted ticket is under review, dashed outline is free. Missing data reads
  "No record", never "Free". Below 760 px it becomes a list per technician.
- **Call:** agent on the left, customer on the right in blue, events in the centre.
- **Handoff case:** reason first, then what to do. Add buttons with
  `with handoff_card(case, key):`. One primary button per case.
- **Timeline:** filled dot is finished, ring is not. Failed steps start open.
- **Tables:** `data_table` for reading, with `kinds` turning codes into chips. Use
  `st.dataframe` only when people need to sort or export.
- **Decision panel:** `info_panel` shows chips, then one sentence, then labelled facts.
- **Connections:** `status_list` for short labelled statuses, as in the sidebar.
- **Voice:** `speak` reads one agent reply aloud, only when the user has switched it on.
- **Empty and error states:** every list and chart has one.

## Charts

- Colour follows the outcome, not the rank, and every row stays visible at zero, so a
  live refresh never moves the bars.
- Keep the order in `theme.DECISION`. Neighbouring colours were checked for colour-blind
  separation in that order. Grey outcomes rely on their row labels.
- Direct numbers on bars, no value axis, no gridlines, no toolbar.
- One series has no legend. Two or more always do. Never use two y-axes or a pie chart.
- Draw on the page background. Do not put charts inside a panel.

## Words

- Plain English and sentence case: "Sent to a person", not "human_handoff". Never show a raw code.
- Say what happened, then what to do: "PostgreSQL is not reachable. Start the database,
  then reload this page."
- Buttons name the action: "Send reply", "Assign to me".
- Never suggest that a person has looked at a case before one has.
- Missing values read "Not given". Never fill them in.

## Do and don't

| Do | Don't |
|---|---|
| Pass plain dicts to components | Query a database in a component |
| Let components escape customer text | Put customer text into `st.html` or `st.markdown` yourself |
| Style through `st.container(key=...)` and its `st-key-*` class | Target Streamlit's `st-emotion-*` classes |
| Keep the fold for visits and their status | Add folds, icons or emoji as decoration |
| Check 1440 px and 420 px in the gallery | Assume a change works at both |

Two traps: `styles.css` must not contain a less-than sign, even in a comment, or Streamlit
drops the whole sheet (`load_css` raises an error first). `st.html` also removes `<svg>`,
so icons are CSS masks.
