# Free card layout — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every element of the card (cover, header, title, artist, album, progress, elapsed, total, controls, bars) can be shown/hidden, moved and resized, by dragging in the settings preview plus numeric X/Y/W/H fields; text and cover scale with the card.

**Architecture:** A pure JS module `ui/layouts.js` computes each element's rectangle (fractions of the card's inner area) from a template (horizontal / vertical / compact, chosen as today) or from the user's custom rects; `Card.qml` places every element absolutely from those rects. The helper only validates the new `rect` type and migrates config v2 → v3. A new "Layout" tab in `DesignPage.qml` edits rects through a pure `ui/layoutedit.js` (move / resize / snap / clamp) and the existing edit session (`page.s()`, Undo, Apply / Cancel).

**Tech Stack:** QML (Qt 6, Kirigami), `.pragma library` JS, Python 3 stdlib helper, `unittest`, `qmltestrunner`.

**Spec:** `docs/superpowers/specs/2026-12-02-free-layout-design.md`

## Global Constraints

- Element ids, exactly: `cover`, `header`, `title`, `artist`, `album`, `progress`, `elapsed`, `total`, `controls`, `bars`.
- `layout.mode` enum: `auto | horizontal | vertical | compact | custom`; default stays `auto`.
- `rect` = `[x, y, w, h]`, fractions of the card's inner area (inside `panel.padding`); valid when all four are numbers, clamped to 0…1, `w, h ≥ 0.02`; default `[]` = "from the template"; malformed → `[]`.
- Draw order, bottom to top: bars, cover, text (header, title, artist, album, elapsed, total), progress, controls.
- Text font size follows its box height (one line fills the box). Cover image stays square, centred in its rect (aspect-fit).
- `auto` keeps today's choice: compact when height < 4.5 × gridUnit, else vertical when width/height < 1.3, else horizontal.
- Templates reproduce today's look at the default card size 540×162, except: in horizontal the cover takes the full height of the song block.
- Controls in templates: over the cover, shown per `controls.show` (hover / always / never); inline row when the cover is hidden or under 3 gridUnits, and in compact. Controls may overlap other elements; no other pair may.
- Config version 2 → 3: `CONFIG_VERSION` in `helper.py` and `version` in `schema.json` both become 3.
- Tests must never connect to 127.0.0.1:47811 nor read/write `~/.config/nowplaying-viz/config.json`; live window checks only via `tools/test-in-docker.sh`.
- Every new UI string goes through `Tr.tr()` and gets a Spanish translation in `translate/es.po`.

## Review Focus

1. A user's v2 config with `title.size: 24` must look the same after upgrade (seeded custom layout), and Undo/Cancel in the editor must restore it. → test in Task 1 (`test_v2_custom_sizes_seed_custom_layout`) and Task 3 (`test_seed_sizes_grow_title_box`).
2. A hand-edited config with a bad rect (`[0.5]`, `"x"`, `[2, -1, 5, 5]`) must not crash the card: fixed or reset to `[]`, card still drawn. → Task 1 (`test_rect_coerce`), Task 3 (`test_resolve_fills_empty_and_bad_rects`).
3. A custom layout made on a wide card, shown on a tall or tiny card (another Plasma instance), stays inside the card and readable (no negative sizes, cover square). → Task 3 (`test_custom_rects_on_other_shapes`).
4. Dragging an element past the card edge or resizing below the minimum must clamp, never produce a rect outside 0…1 or `w/h < 0.02`. → Task 4 (`test_move_clamps_to_card`, `test_resize_respects_minimum`).
5. An imported preset file from 0.4.x (old keys) must migrate the same way as the user's config. → Task 1 (`test_import_old_preset_file_migrates`).

---

### Task 1: Schema and helper — `rect` type, new and removed options, migration v3

**Files:**
- Modify: `package/contents/code/schema.json` (tabs, groups, options)
- Modify: `package/contents/code/helper.py` (`CONFIG_VERSION`, `coerce`, `migrate`, `clean_design`/`read_preset_file`, `design_options`)
- Modify: `package/contents/code/presets/minimal.json`
- Modify: `docs/CONFIG.md` (regenerated), `tools/gen-config-doc.py` (render `rect` and skip `internal`)
- Test: `tests/test_helper.py`

**Interfaces:**
- Produces (schema, read by every later task as `cfg.<key>`):
  - `layout.mode` enum gains `custom` (label "Custom").
  - `layout.cover`, `layout.header`, `layout.title`, `layout.artist`, `layout.album`, `layout.progress`, `layout.elapsed`, `layout.total`, `layout.controls`, `layout.bars`: `{ "type": "rect", "default": [], "internal": true }`.
  - `layout.seedTextSizes.header|title|subtitle|times`: `{ "type": "int", "default": 0, "min": 0, "max": 40, "internal": true }` (0 = no seed).
  - New bools (default `true`): `title.show`, `artist.show`, `album.show`, `elapsed.show`, `total.show`.
  - Removed: `title.size`, `subtitle.size`, `header.size`, `progress.timeSize`, `subtitle.showAlbum`, `progress.showTimes`.
  - `bars.side`, `bars.areaRatio`, `panel.spacing` get `"whenNot": { "layout.mode": "custom" }`.
  - New tab `{ "id": "layout", "label": "Layout" }` after `presets`, with group `{ "id": "layout", "tab": "layout", "label": "Layout" }`; move `layout.mode` into it.
  - Spec flag `"internal": true`: part of a design (kept in presets and exports) but never rendered as a form row.
- Produces (Python): `coerce(value, {"type": "rect"})` → clamped list or `_INVALID`; `migrate(user)` handles `version < 3`; `migrate_design(section) -> None` (the per-section v2→v3 step, reused for imported files).

- [ ] **Step 1: Write the failing tests** in `tests/test_helper.py`

```python
class RectTests(unittest.TestCase):
    def test_rect_coerce(self):
        spec = {"type": "rect", "default": []}
        self.assertEqual(helper.coerce([], spec), [])
        self.assertEqual(helper.coerce([0.1, 0.2, 0.3, 0.4], spec), [0.1, 0.2, 0.3, 0.4])
        self.assertEqual(helper.coerce([2, -1, 5, 0.001], spec), [1, 0, 1, 0.02])
        for bad in ([0.5], "x", [0.1, 0.2, "a", 0.4], [True, 0, 0.5, 0.5], None):
            self.assertIs(helper.coerce(bad, spec), helper._INVALID)

    def test_internal_options_are_design_but_not_ui(self):
        opts = helper.design_options()
        self.assertIn("layout.cover", opts)
        self.assertIn("layout.seedTextSizes.title", opts)
        self.assertTrue(opts["layout.cover"].get("internal"))

class MigrationV3Tests(unittest.TestCase):
    def test_v2_renames_show_flags(self):
        user = {"version": 2, "overrides": {"subtitle": {"showAlbum": False}, "progress": {"showTimes": False}}}
        self.assertTrue(helper.migrate(user))
        o = user["overrides"]
        self.assertEqual(o["album"], {"show": False})
        self.assertEqual(o["elapsed"], {"show": False})
        self.assertEqual(o["total"], {"show": False})
        self.assertNotIn("showAlbum", o.get("subtitle", {}))
        self.assertNotIn("showTimes", o.get("progress", {}))

    def test_v2_default_sizes_are_just_dropped(self):
        user = {"version": 2, "overrides": {"title": {"size": 16, "bold": False}}}
        helper.migrate(user)
        self.assertEqual(user["overrides"]["title"], {"bold": False})
        self.assertNotIn("layout", user["overrides"])

    def test_v2_custom_sizes_seed_custom_layout(self):
        user = {"version": 2, "overrides": {"title": {"size": 24}, "progress": {"timeSize": 14}},
                "presets": {"big": {"header": {"size": 20}}}}
        helper.migrate(user)
        o = user["overrides"]
        self.assertEqual(o["layout"]["mode"], "custom")
        self.assertEqual(o["layout"]["seedTextSizes"], {"title": 24, "times": 14})
        self.assertNotIn("size", o.get("title", {}))
        self.assertEqual(user["presets"]["big"]["layout"]["seedTextSizes"], {"header": 20})

    def test_import_old_preset_file_migrates(self):
        # a 0.4.x export: format 1, old keys
        design, _dropped = helper.clean_design(helper.migrated_copy({"subtitle": {"showAlbum": False, "size": 18}}))
        self.assertEqual(design["album"]["show"], False)
        self.assertEqual(design["layout"]["seedTextSizes"]["subtitle"], 18)
```

Update `test_v1_hide_option_becomes_when_idle` only if it now fails because v1 also runs the v3 step (it must still pass unchanged).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 -m unittest tests.test_helper.RectTests tests.test_helper.MigrationV3Tests -v`
Expected: FAIL (`coerce` returns the list unchanged for `rect`; `migrated_copy` not defined).

- [ ] **Step 3: Implement**
  - `schema.json`: the changes in Interfaces above; `"version": 3`. Default sizes for the seed check: header 12, title 16, subtitle 12, times 11 (today's defaults).
  - `helper.py`: `CONFIG_VERSION = 3`; `rect` branch in `coerce`; `def migrate_design(sec: dict) -> None` doing the v2→v3 renames and the seeding (a size key is "custom" when present and different from its old default; `subtitle.size` seeds `subtitle`, `progress.timeSize` seeds `times`); call it from `migrate()` for overrides and every preset under `if version < 3`, skipping non-dict sections like the v1 step does; `def migrated_copy(design: dict) -> dict` (deep copy + `migrate_design`), used by `read_preset_file` before `clean_design`.
  - `presets/minimal.json`: `subtitle.showAlbum: false` → `album.show: false`.
  - `gen-config-doc.py`: document `rect` as "`[x, y, w, h]`, fractions 0…1, `[]` = from the template"; mark `internal` options "*(set by the layout editor)*".

- [ ] **Step 4: Run all helper tests and the doc check**

Run: `python3 -m unittest discover -s tests -v && python3 tools/gen-config-doc.py && python3 tools/gen-config-doc.py --check`
Expected: all PASS, including `test_config_version_matches_schema`.

- [ ] **Step 5: Commit**

```bash
git add package/contents/code/schema.json package/contents/code/helper.py package/contents/code/presets/minimal.json tools/gen-config-doc.py docs/CONFIG.md tests/test_helper.py
git commit -m "Config v3: rect type, per-element show flags, layout options and migration"
```

### Task 2: DesignPage ignores `internal` options

**Files:**
- Modify: `package/contents/ui/DesignPage.qml:160-185` (`shown`, `rows`)
- Test: `tests/qml/tst_settings_flow.qml` (or a new `tests/qml/tst_design_rows.qml` if that file has no DesignPage fixture)

**Interfaces:**
- Consumes: the `internal` flag from Task 1.
- Produces: `rows` never contains a spec with `internal: true`; `shown(spec)` returns false for it.

- [ ] **Step 1: Write the failing test** `test_internal_options_have_no_row`: give a DesignPage a schema with one normal and one `internal` option in the same group; `compare(page.rows.filter(r => r.kind === "option").map(r => r.key), ["a.normal"])`.
- [ ] **Step 2: Run** `QT_QPA_PLATFORM=offscreen /usr/lib/qt6/bin/qmltestrunner -input tests/qml` — Expected: FAIL on that test.
- [ ] **Step 3: Implement**: treat `spec.internal` like `spec.hidden` in `shown()` and in the `rows` filter.
- [ ] **Step 4: Run** the QML tests again — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Design page: skip internal options"`

### Task 3: `ui/layouts.js` — templates and rect resolution

**Files:**
- Create: `package/contents/ui/layouts.js`
- Test: `tests/qml/tst_layouts.qml`

**Interfaces:**
- Produces:
  - `ELEMENTS`: the ten ids, in draw order (bars, cover, header, title, artist, album, elapsed, total, progress, controls).
  - `pickMode(cfg, widthPx, heightPx, gridUnit) -> "horizontal"|"vertical"|"compact"` (resolves `auto`; returns the fixed mode otherwise; for `custom` returns the template mode `auto` would pick, used to seed).
  - `template(mode, cfg, widthPx, heightPx, gridUnit) -> { <id>: [x,y,w,h] }` — every element, ignoring `show` (callers hide). Honours `bars.side`, `bars.areaRatio`, `panel.spacing`, `layout.seedTextSizes.*` (px → box height hint, overrides the template's default text height).
  - `resolve(cfg, widthPx, heightPx, gridUnit) -> { mode, rects: { <id>: [x,y,w,h] }, visible: { <id>: bool } }` — in `custom`, each valid `cfg.layout[id]` is used and every `[]` or malformed one comes from `template(pickMode(...))`; `visible` from the per-element `show` flags (`controls.show !== "never"`; `bars.show`; `header.show` and media present is Card's business, not here).
  - `textPx(rect, innerHeightPx) -> number` = font pixel size for a one-line box (box height in px × 0.75, floor 6).
  - `coverSquare(rect, innerW, innerH) -> [x,y,side]` in px, centred.

- [ ] **Step 1: Write the failing tests** (`tst_layouts.qml`, `import "../../package/contents/ui/layouts.js" as Layouts`), with a `cfg()` factory holding today's defaults:
  - `test_auto_picks_like_today`: 540×162 → horizontal; 300×300 → vertical; 540×60 with gridUnit 18 → compact.
  - `test_templates_inside_card`: for each mode at 540×162, 300×300, 960×288, 200×60: every rect has 0 ≤ x, y and x+w ≤ 1, y+h ≤ 1 (±1e-9), w, h ≥ 0.02.
  - `test_templates_no_overlap_except_controls`: for the same cases, no two rects among the non-controls text elements + cover + bars intersect.
  - `test_cover_full_height_horizontal`: horizontal at 960×288: cover `y == 0 && h == 1`.
  - `test_bars_side_and_ratio`: horizontal with `bars.side: "left"` → bars.x < cover.x; `bars.areaRatio: 0.3` → bars.w ≈ 0.3 of the inner width minus spacing.
  - `test_seed_sizes_grow_title_box`: title box height with `seedTextSizes.title: 24` > with 0, at 540×162.
  - `test_resolve_fills_empty_and_bad_rects`: custom with `layout.title: [0.1,0.1,0.5,0.2]` and every other rect `[]` → title kept, others equal the template's.
  - `test_custom_rects_on_other_shapes`: the same custom rects resolved at 960×288 and 200×200 → identical fractions; `coverSquare` side == min(w·innerW, h·innerH) and centred.
  - `test_visible_flags`: `album.show: false` → `visible.album === false`; `controls.show: "never"` → `visible.controls === false`.
- [ ] **Step 2: Run** the QML tests — Expected: FAIL ("layouts.js" missing).
- [ ] **Step 3: Implement** `layouts.js`. Template numbers are the builder's call within the constraints; derive default text box heights from today's pixel sizes at 540×162 (header 12, title 16, subtitle 12, times 11 → box ≈ size / 0.75).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "layouts.js: layout templates and rect resolution"`

### Task 4: `ui/layoutedit.js` — editor maths

**Files:**
- Create: `package/contents/ui/layoutedit.js`
- Test: `tests/qml/tst_layoutedit.qml`

**Interfaces:**
- Consumes: `Layouts.resolve`, `Layouts.ELEMENTS` (Task 3).
- Produces:
  - `MIN = 0.02`, `GRID = 0.01`, `SNAP = 0.015` (edge-snap distance, fraction).
  - `move(rects, id, dx, dy, snap: bool) -> rects` (new object; only `id` changes; clamped inside 0…1; snaps x/y and right/bottom edges to the 1 % grid and to the card edges and other visible rects' edges within `SNAP` when `snap`).
  - `resize(rects, id, corner: "tl"|"tr"|"bl"|"br", dx, dy, snap: bool) -> rects` (opposite corner fixed; `w, h ≥ MIN`; clamped).
  - `setField(rects, id, field: "x"|"y"|"w"|"h", value) -> rects` (numeric fields, value in 0…1; clamped; moving x/y keeps w/h).
  - `seedCustom(cfg, widthPx, heightPx, gridUnit) -> { <id>: rect }` = all ten rects from `Layouts.resolve`, used when the first edit switches to custom.

- [ ] **Step 1: Write the failing tests**: `test_move_clamps_to_card` (move by +2,+2 → x+w == 1, y+h == 1), `test_resize_respects_minimum` (resize "br" by −1,−1 → w == h == 0.02), `test_snap_to_grid_and_edges` (move to x=0.013 with snap → 0.01; next to another rect's right edge 0.5 at 0.51 → 0.5; with snap false → unchanged), `test_setField_clamps` (w = 1.5 with x = 0.2 → w == 0.8), `test_seed_custom_has_all_ten`, `test_inputs_not_mutated`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** `layoutedit.js` (`.pragma library`).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "layoutedit.js: move, resize, snap and numeric edits"`

### Task 5: `Card.qml` places every element from rects

**Files:**
- Modify: `package/contents/ui/Card.qml` (replace the `RowLayout`/`ColumnLayout` song block and bar placement, lines ~40–65 and ~300–588)
- Test: `tests/qml/tst_components.qml` (compiles), plus the Docker visual check below

**Interfaces:**
- Consumes: `Layouts.resolve`, `Layouts.textPx`, `Layouts.coverSquare` (Task 3); per-element `show` flags (Task 1).
- Produces: `card.layoutResult` (`resolve(...)` output, for the editor overlay in Task 6); each element item gets `objectName: "el_" + id` so the editor and tests can find it.

- [ ] **Step 1: Implement**: inner area = card minus `panel.padding`; `layoutResult = Layouts.resolve(cfg, innerW, innerH, Kirigami.Units.gridUnit)`; one positioned `Item` per element at `rect × inner size`, in `ELEMENTS` order (z). Text items: `font.pixelSize: Layouts.textPx(rect, innerH)`, elide/marquee as today. Cover: `coverSquare`. Controls: own item; in templates its rect overlaps the cover and it keeps today's hover dimming/visibility rules (`controls.show`); click-on-cover-to-raise unchanged. Header still hidden when there is no media. Remove every use of the removed keys (`title.size`, `subtitle.size`, `header.size`, `progress.timeSize`, `subtitle.showAlbum`, `progress.showTimes`) and of `mode`/`coverSide`/`infoW`/`infoH`.
- [ ] **Step 2: Run** `QT_QPA_PLATFORM=offscreen /usr/lib/qt6/bin/qmltestrunner -input tests/qml` — Expected: PASS (Card compiles; layouts tests still pass).
- [ ] **Step 3: Visual check in Docker only**: `tools/test-in-docker.sh`, plus screenshots of the quickshell card at 540×162, 960×288 and 300×300 with the default preset, `minimal`, `circle`, and a custom layout. Expected: default looks like 0.4.1 except the bigger cover; no clipped text; no gap at 960×288.
- [ ] **Step 4: Commit** `git commit -m "Card: place every element from layout rects"`

### Task 6: Layout tab — preview editor (A) and numeric fields (C)

**Files:**
- Create: `package/contents/ui/LayoutEditor.qml`
- Modify: `package/contents/ui/DesignPage.qml` (show `LayoutEditor` when `page.tab === "layout"`, above the generated rows; `previewAspect` property)
- Modify: `package/contents/settings/settings.qml` (pass `previewAspect = desktop.width / desktop.height`)
- Modify: `package/contents/ui/configDesign.qml` (pass the widget's `width / height`)
- Test: `tests/qml/tst_components.qml` (add `LayoutEditor.qml` to `test_compiles_data`), `tests/qml/tst_settings_flow.qml`

**Interfaces:**
- Consumes: `layoutedit.js` (Task 4), `card.layoutResult` and `objectName` (Task 5), `page.s(path, value)`, `page.g(path)`, `page.undo()`.
- Produces: `LayoutEditor { page: DesignPage; aspect: real }`.

Behaviour (spec "Editor"): template combo (`layout.mode`) + "Reset to template" (sets every `layout.<id>` to `[]`); preview `Card` at `aspect` with an overlay of selectable boxes and four corner handles on the selected one; drag = `move`, handle drag = `resize`, Shift held = `snap: false`; element list with an eye toggle (writes the element's `show`; `controls` cycles `hover → always → never`); X / Y / W / H spin boxes in % for the selected element (`setField`). The first move/resize/field edit while not `custom` does, in one batch: `layout.mode = "custom"`, all ten `layout.<id>` from `seedCustom`, every `layout.seedTextSizes.*` = 0 — then the edit. Every write goes through `page.s()` so Undo, Apply and Cancel work unchanged.

- [ ] **Step 1: Write the failing test** in `tst_settings_flow.qml`: `test_first_drag_switches_to_custom` — with a stub helper, call the editor's `moveSelected(0.1, 0)` on `title` in mode `horizontal`; expect pending changes to contain `layout.mode: "custom"`, ten `layout.*` rects, `layout.seedTextSizes.title: 0`, and title.x increased by 0.1.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** `LayoutEditor.qml` and the wiring above (expose `moveSelected(dx, dy)` / `resizeSelected(corner, dx, dy)` as functions so tests can drive them).
- [ ] **Step 4: Run** the QML tests — Expected: PASS.
- [ ] **Step 5: Manual check in Docker**: open `nowplaying-viz settings` against a scratch helper (`NPV_PORT`, scratch `XDG_CONFIG_HOME`); drag, resize, hide, Undo, Cancel (card returns to before), Apply (card shows the change).
- [ ] **Step 6: Commit** `git commit -m "Layout tab: drag, resize and hide elements in the preview"`

### Task 7: Translations, docs, changelog

**Files:**
- Modify: `translate/es.po` (and the `.pot` via `tools/extract-messages.sh`), `CHANGELOG.md`, `docs/ARCHITECTURE.md` (layouts.js / layoutedit.js / LayoutEditor), `README.md` + `README.es.md` (feature line), `AGENTS.md` if it lists layout options.

- [ ] **Step 1: Run** `tools/extract-messages.sh`, translate every new msgid in `translate/es.po`, then `msgfmt --check -o /dev/null translate/*.po` — Expected: no errors, no untranslated new strings.
- [ ] **Step 2: Changelog** under "Unreleased": added free layout; changed text sizes now follow their box; migration note (custom text sizes become a custom layout).
- [ ] **Step 3: Full check**: `python3 -m unittest discover -s tests -v && QT_QPA_PLATFORM=offscreen /usr/lib/qt6/bin/qmltestrunner -input tests/qml && python3 tools/gen-config-doc.py --check && tools/test-in-docker.sh` — Expected: all PASS.
- [ ] **Step 4: Commit** `git commit -m "Free layout: translations and docs"`
