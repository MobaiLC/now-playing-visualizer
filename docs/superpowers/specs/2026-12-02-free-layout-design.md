# Free card layout — Design

Status: draft for approval (2026-12-02)

## Intent

The owner wants the card to be as customizable as possible. Today the bars
have 53 options, but the card itself has almost none: three fixed layouts
(`layout.mode`: horizontal / vertical / compact), one font, cover size fixed
by a formula (at most 40 % of the song block width), text sizes in fixed
pixels. On a large card (960×288 on the owner's Hyprland desktop) the cover
and text stay small and leave an empty gap.

The owner asked to be able to **move and hide every element of the card**,
and to fix the cover/text sizing. This document covers that. Two related
requests are separate follow-up projects (see Non-goals).

## Goals

- Every element can be shown or hidden, moved, and resized.
- Editing happens by **dragging in the settings preview** (approach A), with
  **numeric X / Y / width / height fields** for the selected element as fine
  control (approach C). The owner picked A + C.
- Elements scale with the card: a bigger card gives a bigger cover and
  bigger text, with no gaps.
- The three current layouts survive as starting templates, so existing
  presets and configs keep looking roughly the same.
- Works identically in the Plasma widget and the Hyprland quickshell card
  (both draw `ui/Card.qml`).

## Non-goals (follow-up projects, in this order)

1. **Settings reorganization:** remove repeated options and split the Design
   page into more tabs (today "Panel and song" holds ~30 options). Done after
   this, so the new tabs include the layout editor.
2. **Desktop card size and position in the settings UI** (`desktop.*` options
   are currently hidden from the UI, edited in config.json only).
3. Wallpaper colour mode (today done by an external script, `npv-colores`).

Also not in scope: dragging on the live desktop card or the Plasma panel
(rejected approach B), free rotation, per-element fonts, the Plasma panel
(compact) representation.

## Anti-goals

- Losing or garbling a user's existing design on upgrade.
- An editor that only works at one card size (layouts must be relative).
- Tests touching the owner's live helper (port 47811) or
  `~/.config/nowplaying-viz/config.json`; live window checks only in Docker
  (see the vault's handoff safety rules).

## Approaches considered

- **A. Drag in the settings preview** — chosen. The settings window already
  has a live preview and the Apply / Cancel edit session (ADR 005), so no
  new edit lifecycle is needed, and it is built once for both desktops.
- **B. Edit mode on the desktop card itself** — rejected: clashes with
  Plasma's own widget dragging, and would have to be built twice (Plasma and
  quickshell).
- **C. Numbers only** — kept as a complement to A, not on its own: precise
  but tedious for playing with a design.

## Elements

`cover`, `header`, `title`, `artist`, `album` (album or source line),
`progress` (the bar), `elapsed`, `total` (the two time labels, separate),
`controls` (previous / play-pause / next, plus shuffle / repeat when the
player has them), `bars` (the visualizer).

## Data model

- `layout.mode`: enum `auto | horizontal | vertical | compact | custom`
  (adds `custom`). Non-custom modes compute every rectangle from a template;
  `auto` keeps today's choice by aspect ratio.
- `layout.<element>`: new schema type `rect` — `[x, y, w, h]` as fractions of
  the card's inner area (0…1). Used only when `layout.mode` is `custom`.
  Default `[]` = "take it from the template". The helper only validates:
  clamps to 0…1 and `w, h ≥ 0.02`, and turns a malformed rect into `[]`
  (it never computes templates; it doesn't know the card size). When the
  editor switches to `custom` it writes all ten rects. Card.qml fills any
  `[]` rect from `layouts.js` at draw time. *(builder-check answer, my call)*
- One custom layout can be shown on cards of different shapes (several
  Plasma instances share one config). Rects simply stretch with the card;
  the cover keeps a square image, centred in its rect (aspect-fit); text
  follows its box height. *(my call)*
- Visibility: one bool per element, next to its other options, as today:
  `cover.show`, `header.show`, `progress.show`, `bars.show` exist;
  add `title.show`, `artist.show`, `album.show`, `elapsed.show`,
  `total.show`. `controls.show` stays the existing enum
  (`hover | always | never`).
- Draw order (fixed): bars, cover, text, progress, controls on top.
- Text size: a text element's font size follows its box height (one line
  fills the box). This replaces `title.size`, `subtitle.size`,
  `header.size` and `progress.timeSize`, which are removed. Templates set
  box heights that reproduce today's default sizes at the default card size
  (540×162).
- `bars.side`, `bars.areaRatio` and `panel.spacing` become template
  parameters: shown only when `layout.mode` is not `custom`.

## Templates

A pure JS module (`ui/layouts.js`, `.pragma library`) returns the rect of
every element for a mode, the card's size **in pixels** (so `auto` keeps
choosing compact by pixel height, as today) and the template parameters
above. It reproduces today's horizontal / vertical / compact arrangement,
with one change: the cover takes the full height of the song block in
horizontal mode (fixes the gap). `Card.qml` positions every element from
these rects instead of nested `RowLayout` / `ColumnLayout`.

Controls in templates *(owner's choice: as today)*: the controls rect sits
over the cover and the controls show on hover, so the default look doesn't
change and title / artist keep their space. When the cover is hidden or
too small (today: under 3 grid units) and in compact mode, templates put
them in the inline row, as today. Controls are the one element allowed to
overlap others; the no-overlap test excludes them. In `custom` they can be
dragged anywhere.

## Editor (settings window and Plasma Configure page)

A new **Layout** tab (the reorganization project may rename or move it):

```
┌ Layout ───────────────────────────────────────────────┐
│ Starting layout: [Horizontal ▾]   [Reset to template] │
│ ┌──────────── preview (current card aspect) ────────┐ │
│ │ ┌──────┐ Title ················  ┊ ▂▄▆█▆▄▂ ┊    │ │
│ │ │cover │ Artist                  ┊  bars    ┊    │ │
│ │ └──────┘ ━━━━━━━━━━━━━━━  1:02   ┊          ┊    │ │
│ └───────────────────────────────────────────────────┘ │
│ Elements          │  Selected: Title                  │
│ 👁 Cover          │  X [32 %] Y [ 8 %]                │
│ 👁 Title    ◀     │  W [40 %] H [18 %]                │
│ ⊘ Album           │                                   │
└───────────────────────────────────────────────────────┘
```

- Click an element in the preview or the list to select it; drag to move;
  drag a corner handle to resize. Snap to a 1 % grid and to the card edges
  and other elements' edges (hold Shift to disable snapping).
- The eye toggles `show`. Hidden elements stay in the list, greyed out.
- The first move or resize while a template is active switches
  `layout.mode` to `custom`, seeded with the template's current rects.
  Choosing a template again overwrites the custom rects (Undo can restore).
- Every change goes through the existing edit session: live preview,
  Undo, Apply / OK / Cancel.
- The preview uses the real card's aspect ratio: in Hyprland
  `desktop.width/height`, in Plasma the widget's current size.

## Migration (config version 2 → 3)

In `migrate()` (helper.py), for overrides and every saved preset:
`subtitle.showAlbum` → `album.show`; `progress.showTimes` → `elapsed.show`
and `total.show`; remove `title.size`, `subtitle.size`, `header.size`,
`progress.timeSize`.

Text sizes changed from the default are **not lost** *(owner's choice)*:
that section becomes a custom layout that keeps them. The helper can't
compute rects (no card size), so migration sets `layout.mode: custom`,
leaves the rects `[]`, and moves the old sizes to a hidden
`layout.seedTextSizes` (`{title: 24, …}`, not shown in the UI).
`layouts.js` takes those sizes as box-height hints when filling `[]`
rects, so the card looks as before. The first edit in the layout editor
writes all rects and clears `layout.seedTextSizes`. Sections that only
had default sizes just lose the keys. Imported preset files go through
the same migration (`clean_design`). `layout.mode` values carry over unchanged. Bump
`CONFIG_VERSION` and `schema.json` `version`. Built-in presets that set the
removed keys are updated in the repo (`minimal.json` uses
`subtitle.showAlbum`).

## Tests

- Python: migration v2 → v3 (overrides, presets, imported files; custom
  text sizes → `custom` + `seedTextSizes`), `rect` validation (clamping,
  malformed → `[]`).
- QML tests (`tests/qml`): `layouts.js` templates — no overlaps between
  text elements (controls excluded), everything inside 0…1, cover
  full-height in horizontal, `seedTextSizes` hints respected.
- Docker only for live window checks.

## Left to the builder

Exact template numbers, snapping thresholds, handle size, how the element
list looks (Kirigami components to use), the `rect` field widget, and the
translation strings (Spanish in `translate/es.po`).
