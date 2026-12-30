---
name: Incident triage
description: Incidents read like a seismological bulletin, with every service on one clock.
colors:
  ground: "#f2f6f6"
  ground-dark: "#0e1c21"
  surface: "#ffffff"
  surface-dark: "#13262c"
  ink: "#11262d"
  ink-dark: "#e3eced"
  quiet: "#48626a"
  quiet-dark: "#a3b8bd"
  line: "#d3dedf"
  line-dark: "#294249"
  edge: "#6f898f"
  edge-dark: "#6d888e"
  rail: "#0f3a42"
  rail-dark: "#0a2a31"
  rail-ink: "#d5e6e6"
  chosen: "#d9ebe8"
  chosen-dark: "#1d3d45"
  action: "#155ca8"
  action-dark: "#7db3ec"
  on-action: "#ffffff"
  on-action-dark: "#08202f"
  action-over: "#0f4a8a"
  action-over-dark: "#9cc6f3"
  bad: "#b3261e"
  bad-dark: "#ff8f85"
  bad-wash: "#fbeae8"
  bad-wash-dark: "#3a2226"
  warn: "#8a5200"
  warn-dark: "#e6ad62"
  good: "#1b6a44"
  good-dark: "#6fc79a"
  pen-0: "#155ca8"
  pen-0-dark: "#5b9be0"
  pen-1: "#1c7a4c"
  pen-1-dark: "#3f9d6c"
  pen-2: "#7a4fa3"
  pen-2-dark: "#a57fd1"
  pen-3: "#a65f00"
  pen-3-dark: "#c4822a"
typography:
  h1:
    fontFamily: "'Public Sans', system-ui, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "-0.012em"
  finding:
    fontFamily: "'Public Sans', system-ui, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.006em"
  h2:
    fontFamily: "'Public Sans', system-ui, sans-serif"
    fontSize: "1.1875rem"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.006em"
  h3:
    fontFamily: "'Public Sans', system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 650
    lineHeight: 1.4
  body:
    fontFamily: "'Public Sans', system-ui, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.5
  small:
    fontFamily: "'Public Sans', system-ui, sans-serif"
    fontSize: "0.8125rem"
  mono:
    fontFamily: "ui-monospace, 'SF Mono', Menlo, Consolas, monospace"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.55
rounded:
  control: "5px"
  panel: "6px"
components:
  button:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0.375rem 0.75rem"
    height: "2.25rem"
  button-hover:
    backgroundColor: "{colors.chosen}"
  button-primary:
    backgroundColor: "{colors.action}"
    textColor: "{colors.on-action}"
    rounded: "{rounded.control}"
    padding: "0.375rem 0.75rem"
    height: "2.25rem"
  button-primary-hover:
    backgroundColor: "{colors.action-over}"
  button-danger:
    backgroundColor: "{colors.bad}"
    textColor: "{colors.on-action}"
    rounded: "{rounded.control}"
    padding: "0.375rem 0.75rem"
    height: "2.25rem"
  button-link:
    textColor: "{colors.action}"
    padding: "0 0.25rem"
    height: "1.75rem"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0.375rem 0.75rem"
    height: "2.25rem"
  error-note:
    backgroundColor: "{colors.bad-wash}"
    textColor: "{colors.bad}"
    rounded: "{rounded.control}"
    padding: "0.5rem 0.75rem"
  record:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.panel}"
    padding: "0.875rem 1.25rem 0.75rem"
---

# Design System: Incident triage

Taken from the built app. The source is `web/src/index.css`; if the two disagree, the CSS is right and this file
needs updating.

## Overview

**Creative North Star: "The Seismological Bulletin"**

An incident page reads in order: one chart of every service on one clock, then the finding, then the readings it
rests on. The ground is cool paper, the rail is deep sea green, and lists and tables are separated by thin lines.
Bordered panels are kept for things that stand apart from the page, such as the chart, a comment or a question.

The app is for someone checking an answer quickly, often at night. Text is compact, numbers line up, and states are
written out in words.

**Key Characteristics:**

- Flat, with 1px lines and no shadows.
- One typeface, Public Sans, with tabular figures everywhere.
- Four pen inks for services, kept across the chart, logs and traces.
- Light and dark follow the system setting.

## Colors

Cool, slightly green neutrals, one blue for actions, and three state colours. In the frontmatter, `name` is the light
value and `name-dark` the dark one. In the CSS they are one variable, `--name: light-dark(light, dark)`.

### Primary

- **Action** (`--action`, hover `--action-over`, text on it `--on-action`): links, the primary button, focus rings,
  the current tab's underline and the agent's marks on the Accuracy page.

### Secondary

- **Bad** (`--bad`, fill `--bad-wash`): failed requests and spans, error log levels, critical severity, the open
  status mark, wrong answers, error notes, the running failure in the Lab, and the danger button.
- **Warn** (`--warn`): major severity, the acknowledged mark, warning logs, low confidence, the New and Updated words
  in the list, and agent lookups that failed.
- **Good** (`--good`): the resolved mark, right answers and "saved".

### Tertiary

- **Pens** (`--pen-0` blue, `--pen-1` green, `--pen-2` purple, `--pen-3` ochre): services only. Set through the
  classes `pen-0` to `pen-3`, which fill `--pen`.

### Neutral

- **Ground** (`--ground`): the page. **Surface** (`--surface`): controls and panels.
- **Ink** (`--ink`): text. **Quiet** (`--quiet`): secondary text, table heads, times.
- **Line** (`--line`): dividers and panel borders. **Edge** (`--edge`): control borders and table heads.
- **Chosen** (`--chosen`): hovered rows, pressed filters, picked options.
- **Rail** (`--rail`, text `--rail-ink`): the side menu, dark in both themes. Its current page is #d9ebe8 with
  #0f3a42 text in both.

### Named Rules

**The Two Values Rule.** Every new colour gets a light and a dark value through `light-dark()`, with
`color-scheme: light dark` on the root. There is no theme switch and no `prefers-color-scheme` block. Only the rail
uses fixed colours.

**The First Seen Rule.** Services take pens in the order they first reported in, then by name, so a new service never
recolours an old one. The fifth and later all share `--quiet` (`pen-rest`), so a service is always named beside its
ink. Get the class from `usePens`; don't assign one by hand.

**The Shape and Word Rule.** No state is shown by colour alone. A failure has its own shape on the chart and is also
written ("69 failed", "Failed"). Severity and status have a mark and a word.

## Typography

**Body Font:** Public Sans (system-ui, sans-serif), served from `web/src/fonts`.
**Mono Font:** ui-monospace ('SF Mono', Menlo, Consolas, monospace).

### Hierarchy

- **h1** (700, 1.5rem, 1.25): the page or incident title.
- **Finding** (700, 1.375rem, 1.3): the cause, the largest heading under the title.
- **h2** (700, 1.1875rem, 1.3): sections. The chart's own h2 is 1rem.
- **h3** (650, 1rem, 1.4): parts of a section.
- **Body** (400, 0.9375rem, 1.5): everything else. Paragraphs stop at 70ch.
- **Small** (0.8125rem, inherits weight and line height): table heads, filter labels, chart labels and notes.
- **Mono** (400, 0.8125rem, 1.55): `pre` blocks and log or span attributes. Log lines in the list stay in Public Sans.

Emphasis inside text uses weight 600 or 650, not size.

### Named Rules

**The UTC Rule.** Every clock time and date is UTC. Format them with `clock`, `day` or `dayAndTime` from
`web/src/words.ts`, never with the browser's local time. `ago` gives relative ages up to 48 hours, then the date.
The chart says so once for the whole incident page, beside its title.

## Layout

A 13.5rem rail stays in view beside the content, which is at most 88rem wide with 1.5rem 2rem 4rem of padding. Findings
are two columns: the diagnosis, and the steps at 17rem to 23rem. Account pages are one centred column of 25rem.

Gaps are mostly 0.5rem, 0.75rem, 1rem and 1.25rem. Sections of a page are 2.25rem apart.

- **At 68rem and below:** findings become one column, the incident list drops the assignee, and trace names take 40%.
- **At 52rem and below:** the rail becomes a bar across the top without nav icons, content padding is 1rem 1rem 3rem,
  incident and Lab table rows wrap into stacked blocks, and chart labels become a plain list above the chart.

Two other conditions are separate from these: chart strokes thin from 2px to 1px when the chart itself is 56rem or
narrower, and touch screens get larger controls (see Buttons).

## Elevation & Depth

No shadows. Depth is `--surface` on `--ground` with a 1px border. Hover changes the fill or the border and nothing moves.

Transitions are colour only, 160ms cubic-bezier(0.22, 1, 0.36, 1) (`--ease`). Loading bars and the working dot pulse in
opacity. `prefers-reduced-motion: reduce` turns all of it off.

## Shapes

Controls and notes have 5px corners, panels 6px. Rows, evidence and trace spans are square with a 1px line below.
Joined filter buttons round only the outer corners. Icons are drawn on a 20-unit grid as 1.7 strokes with round ends, in
the text's colour (`Icon` in `web/src/components/ui.tsx`).

## Components

### Buttons

Compact and bordered. Weight 600, 1px `--edge` border, `--surface` fill.

- **Sizes:** buttons, selects, inputs and rail links are at least 2.25rem tall, and 2.75rem on touch screens
  (`pointer: coarse`). Sign out is 2rem, and also 2.75rem on touch.
- **Hover:** `--chosen` fill, `--ink` border. **Active:** `--line` fill.
- **Focus:** 2px solid `--action` outline, 2px away, white on the rail.
- **Disabled:** 0.6 opacity and a not-allowed cursor.
- **Primary:** `--action` fill, for the main next step. **Danger:** `--bad` fill, only to confirm a removal after a link
  button has asked for it. **Link:** underlined text, 1.75rem tall, and also 2.75rem on
  touch.

### Inputs

Same box as a button. The label sits above at weight 600 with an optional small hint below. Hover turns the border `--ink`.
Errors are an `.error-note` in words, with "Try again" where a retry makes sense.

### Navigation

Rail links have an icon and a word; the current page has the pale fill and weight 650. Tabs are words over a 1px line,
with a 2px `--action` underline on the current one. Filter choices are joined buttons; the pressed one has a `--chosen`
fill, an `--ink` border and weight 650. Site admin has a rail of its own: its name on top (`.where`) and the way back to
the workspaces at the foot (`.foot`), where the other rail has the way in.

### Deleting

A button names what it does; the click asks for your password in place (`WithPassword`) and turns the button `--bad`, with
Cancel beside it. Smaller steps, like signing someone out, ask for a second click (`Sure`). What will be lost is written
above the button before anyone presses it.

### Severity and status

Severity is one, two or three tall strokes out of three, with Minor, Major or Critical. Status is a ring (Open), a half
filled ring (Acknowledged) or a ring with a tick (Resolved), each with its word. Use `SeverityMark` and `StatusMark`.

### Tables and lists

Heads are small, `--quiet`, weight 600, over an `--edge` line. Rows are divided by `--line`, and rows that open a page (`.rows`: incidents,
users, workspaces), evidence and log lines fill with `--chosen` on hover. Number columns align right. An incident that changed keeps a pale yellow row
(#fff6d9, dark #33311d) and the word New or Updated until someone opens it.

### Panels

`--surface`, a 1px `--line` border and 6px corners. Used for the chart, comments and the "Was this the cause?" question.
A running failure in the Lab uses `--bad-wash` with a `--bad` border, and a new secret has an `--edge` border.
A notice (`.scope`) has 5px corners and ordinary text, with its link at the end: the line over the demo, and where logs
were deleted. Whether an alert arrived uses the same check, cross and words as a verdict.

### The record

The chart of requests by service, in `web/src/components/Record.tsx`. It sits above the tabs on findings, logs
and traces.

- **Rows:** 3rem per service, each with its name and pen. A stroke is one slice of time; taller is slower, on a log scale.
- **Failure:** the stroke turns `--bad`, is never shorter than 0.3 of full height, and has a separate short foot below it.
- **Moments:** a dashed `--ink` line for a change, solid `--bad` where failures began, solid `--ink` for opened and
  resolved. Each has a label and time, but only the six changes nearest the opening are named; the rest are counted.
- **Evidence:** a 0.625rem diamond at the foot of the chart for each cited reading.
- **Reading line:** a pointer or the left and right arrow keys read every service at one moment; Escape clears it. Key
  moves are announced to screen readers.
- **Table:** the same totals are always available under "Show as a table".

### Traces

One row per span with its service in words. The bar uses the service's pen even when the span failed; the failure is the
word "Failed" and a `--bad` name.

## Do's and Don'ts

### Do:

- **Do** pair every failure with a word, and with a shape where it is drawn.
- **Do** use the variables above, and add any new one with `light-dark()`.
- **Do** take service inks from `usePens` and print the service's name.
- **Do** format times with the UTC helpers in `web/src/words.ts`.
- **Do** keep buttons, selects and inputs at 2.25rem or more, and those, tabs and the back link at 2.75rem on touch screens.
- **Do** check new pages at 68rem and 52rem, in light and dark.
- **Do** show telemetry as plain text.

### Don't:

- **Don't** use a pen colour for anything but a service.
- **Don't** add shadows or movement on hover.
- **Don't** set long text in mono; it is for raw output and attributes.
- **Don't** make a low confidence, unclear or failed investigation look quieter than a successful one.
