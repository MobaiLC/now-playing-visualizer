// SPDX-FileCopyrightText: 2026 MobaiLC
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtTest
import "../../package/contents/settings/flow.js" as Flow

// The standalone settings window's Cancel / Apply / OK / close logic.
TestCase {
    name: "SettingsFlow"
    when: windowShown

    function test_ok_waits_for_ack() {
        const s = Flow.next("idle", "ok", true);
        compare(s.state, "committing");
        compare(s.actions, ["send-commit", "start-timer"]);
        const a = Flow.next(s.state, "ack", false);
        compare(a.actions, ["quit"]);
    }

    function test_ok_times_out_without_ack() {
        const s = Flow.next(Flow.next("idle", "ok", true).state, "timeout", true);
        compare(s.state, "error");
        verify(s.actions.includes("show-error"));
        verify(!s.actions.includes("quit"));
    }

    function test_late_ack_after_timeout_does_not_quit() {
        const s = Flow.next("error", "ack", false);
        compare(s.state, "idle");
        verify(!s.actions.includes("quit"));
    }

    function test_timeout_outside_ok_is_ignored() {
        compare(Flow.next("idle", "timeout", true), { state: "idle", actions: [] });
    }

    function test_cancel_quits() {
        compare(Flow.next("idle", "cancel", true).actions, ["quit"]);
        compare(Flow.next("error", "cancel", true).actions, ["quit"]);
    }

    function test_close_with_changes_asks() {
        const s = Flow.next("idle", "close", true);
        compare(s.state, "closing");
        compare(s.actions, ["ask"]);
    }

    function test_close_without_changes_quits() {
        compare(Flow.next("idle", "close", false).actions, ["quit"]);
    }

    function test_close_during_ok_keeps_waiting() {
        const s = Flow.next("committing", "close", true);
        compare(s, { state: "committing", actions: [] });
        compare(Flow.next(s.state, "ack", false).actions, ["quit"]);
        verify(Flow.next(s.state, "timeout", true).actions.includes("show-error"));
    }

    function test_apply_stays_open() {
        const s = Flow.next("idle", "apply", true);
        compare(s.state, "idle");
        compare(s.actions, ["send-commit"]);
        // the answer to Apply doesn't close the window
        compare(Flow.next(s.state, "ack", false).actions, []);
    }

    // ---- Layout tab ----------------------------------------------------------
    // DesignPage with a bad --port, so no helper is contacted; the edits stay
    // in page.pending, which is what would be sent as one setDesign.
    function layoutPage(mode) {
        const c = Qt.createComponent("../../package/contents/ui/DesignPage.qml");
        if (c.status === Component.Error && /module "[^"]+" (is not installed|plugin "[^"]+" not found)/.test(c.errorString()))
            skip(c.errorString().trim());
        verify(c.status === Component.Ready, c.errorString());
        // on the window's root: TestCase itself is invisible, so it gets no mouse
        // events; narrow, so the preview fits in the 200 px test window
        const page = createTemporaryObject(c, parent, { commandLine: ["qml", "--port", "bad"], tab: "layout", width: 300 });
        page.d = {
            layout: {
                mode: mode,
                cover: [], header: [], title: [], artist: [], album: [],
                progress: [], elapsed: [], total: [], controls: [], bars: [],
                seedTextSizes: { header: 12, title: 16, subtitle: 12, times: 11 }
            },
            // no "panel": the preview cards wait for it, and would need the
            // whole config; the layout maths falls back to today's spacing
            bars: { show: true, side: "right", areaRatio: 0.45 },
            cover: { show: true }, header: { show: true }, title: { show: true },
            artist: { show: true }, album: { show: true }, progress: { show: true },
            elapsed: { show: true }, total: { show: true }, controls: { show: "hover" }
        };
        const ed = findChild(page, "layoutEditor");
        verify(ed, "no layoutEditor in DesignPage");
        tryVerify(() => ed.innerW > 0 && ed.innerH > 0);
        return { page: page, ed: ed };
    }

    function test_first_drag_switches_to_custom() {
        const t = layoutPage("horizontal");
        t.ed.selected = "title";
        const before = t.ed.rects.title.slice();
        t.ed.moveSelected(0.1, 0);
        const p = t.page.pending;
        compare(p["layout.mode"], "custom");
        const rects = Object.keys(p).filter(k => /^layout\.[a-z]+$/.test(k) && k !== "layout.mode");
        compare(rects.length, 10);
        for (const k of ["header", "title", "subtitle", "times"])
            compare(p["layout.seedTextSizes." + k], 0);
        // snapping may shift it by up to SNAP (0.015)
        fuzzyCompare(p["layout.title"][0], before[0] + 0.1, 0.0151);
        compare(p["layout.title"][2], before[2]);
        compare(t.page.g("layout.mode"), "custom");
    }

    function test_later_edits_write_only_their_rect() {
        const t = layoutPage("horizontal");
        t.ed.selected = "title";
        t.ed.moveSelected(0.1, 0);
        t.page.flushNow();
        const before = t.ed.rects.title.slice();
        t.ed.resizeSelected("br", 0.05, 0.05, false);
        compare(Object.keys(t.page.pending), ["layout.title"]);
        fuzzyCompare(t.page.pending["layout.title"][2], before[2] + 0.05, 1e-9);
    }

    // a v2 config migrated by an earlier build: custom, but sized by seeds
    function test_first_edit_of_seeded_custom_freezes_rects_and_drops_seeds() {
        const t = layoutPage("custom");
        t.ed.selected = "title";
        t.ed.moveSelected(0, 0.01, false);
        const p = t.page.pending;
        const rects = Object.keys(p).filter(k => /^layout\.[a-z]+$/.test(k) && k !== "layout.mode");
        compare(rects.length, 10);
        for (const k of ["header", "title", "subtitle", "times"])
            compare(p["layout.seedTextSizes." + k], 0);
        t.page.flushNow();
        t.ed.moveSelected(0, 0.01, false);
        compare(Object.keys(t.page.pending), ["layout.title"]);
    }

    function test_reset_to_template_drops_seeds() {
        const t = layoutPage("horizontal");
        t.ed.resetToTemplate();
        for (const k of ["header", "title", "subtitle", "times"])
            compare(t.page.pending["layout.seedTextSizes." + k], 0);
    }

    function test_compact_hidden_elements_stay_hidden_in_custom() {
        const t = layoutPage("compact");
        t.ed.selected = "title";
        t.ed.moveSelected(0, 0.01, false);
        const p = t.page.pending;
        for (const id of ["header", "album", "progress", "elapsed", "total"])
            compare(p[id + ".show"], false, id);
        verify(!("title.show" in p));
    }

    function box(t, id) {
        const b = findChild(t.page, "box_" + id);
        verify(b, "no box for " + id);
        return b;
    }

    // in horizontal the controls' rect is the cover's centre square
    function test_press_on_cover_selects_cover_not_controls() {
        const t = layoutPage("horizontal");
        t.ed.selected = "title";
        const cover = box(t, "cover");
        mousePress(cover, cover.width / 2, cover.height / 2);
        mouseRelease(cover, cover.width / 2, cover.height / 2);
        compare(t.ed.selected, "cover");
        compare(Object.keys(t.page.pending), []);
    }

    function test_controls_picked_from_the_list_drags_itself() {
        const t = layoutPage("horizontal");
        t.ed.selected = "controls";
        const before = t.ed.rects.controls.slice();
        const cover = box(t, "cover"), x = cover.width / 2, y = cover.height / 2;
        mousePress(cover, x, y);
        mouseMove(cover, x + 40, y, -1, Qt.LeftButton);
        mouseMove(cover, x + 80, y, -1, Qt.LeftButton);
        mouseRelease(cover, x + 80, y);
        compare(t.ed.selected, "controls");
        verify(t.page.pending["layout.controls"][0] > before[0]);
        compare(t.page.pending["layout.cover"], t.ed.rects.cover);
    }

    function test_click_with_jitter_writes_nothing() {
        const t = layoutPage("horizontal");
        const title = box(t, "title"), x = title.width / 2, y = title.height / 2;
        mousePress(title, x, y);
        mouseMove(title, x + 1, y, -1, Qt.LeftButton);
        mouseRelease(title, x + 1, y);
        compare(t.ed.selected, "title");
        compare(Object.keys(t.page.pending), []);
        compare(t.page.g("layout.mode"), "horizontal");
    }
}
