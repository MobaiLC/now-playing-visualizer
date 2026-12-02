// SPDX-FileCopyrightText: 2026 MobaiLC
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtTest
import "../../package/contents/ui/layouts.js" as Layouts

// Layout templates and the resolution of custom rects.
TestCase {
    name: "Layouts"

    readonly property var modes: ["horizontal", "vertical", "compact"]
    readonly property var sizes: [[540, 162], [300, 300], [960, 288], [200, 60]]
    readonly property real gu: 18

    // today's defaults
    function cfg(over) {
        const c = {
            layout: {
                mode: "auto",
                cover: [], header: [], title: [], artist: [], album: [],
                progress: [], elapsed: [], total: [], controls: [], bars: [],
                seedTextSizes: { header: 0, title: 0, subtitle: 0, times: 0 }
            },
            bars: { show: true, side: "right", areaRatio: 0.45 },
            panel: { spacing: 16, padding: 14 },
            cover: { show: true }, header: { show: true }, title: { show: true },
            artist: { show: true }, album: { show: true }, progress: { show: true },
            elapsed: { show: true }, total: { show: true }, controls: { show: "hover" }
        };
        if (over)
            over(c);
        return c;
    }

    function overlaps(a, b) {
        const e = 1e-9;
        return a[0] + a[2] > b[0] + e && b[0] + b[2] > a[0] + e
            && a[1] + a[3] > b[1] + e && b[1] + b[3] > a[1] + e;
    }

    function test_elements_in_draw_order() {
        compare(Layouts.ELEMENTS, ["bars", "cover", "header", "title", "artist", "album",
                                   "elapsed", "total", "progress", "controls"]);
    }

    function test_auto_picks_like_today() {
        compare(Layouts.pickMode(cfg(), 540, 162, gu), "horizontal");
        compare(Layouts.pickMode(cfg(), 300, 300, gu), "vertical");
        // inner sizes in; the switch is on the outer size (inner + 2 * padding 14)
        compare(Layouts.pickMode(cfg(), 540, 40, gu), "compact");
        compare(Layouts.pickMode(cfg(), 540, 4.5 * 18 - 28 + 1, gu), "horizontal");
        compare(Layouts.pickMode(cfg(), 540, 4.5 * 18 - 28 - 1, gu), "compact");
        // outer 263 / 205 = 1.28 is vertical; the inner 235 / 177 = 1.33 alone would be horizontal
        compare(Layouts.pickMode(cfg(), 235, 177, gu), "vertical");
        compare(Layouts.pickMode(cfg(c => c.layout.mode = "vertical"), 540, 162, gu), "vertical");
        compare(Layouts.pickMode(cfg(c => c.layout.mode = "custom"), 540, 162, gu), "horizontal");
    }

    function test_templates_inside_card() {
        const e = 1e-9;
        for (const m of modes) for (const s of sizes) {
            const t = Layouts.template(m, cfg(), s[0], s[1], gu);
            for (const id of Layouts.ELEMENTS) {
                const r = t[id];
                const where = `${m} ${s} ${id} ${r}`;
                verify(r && r.length === 4, where);
                verify(r[0] >= -e && r[1] >= -e, where);
                verify(r[0] + r[2] <= 1 + e && r[1] + r[3] <= 1 + e, where);
                verify(r[2] >= 0.02 - e && r[3] >= 0.02 - e, where);
            }
        }
    }

    function test_templates_no_overlap_except_controls() {
        const ids = Layouts.ELEMENTS.filter(id => id !== "controls");
        for (const m of modes) for (const s of sizes) {
            const t = Layouts.template(m, cfg(), s[0], s[1], gu);
            for (let i = 0; i < ids.length; i++) for (let j = i + 1; j < ids.length; j++)
                verify(!overlaps(t[ids[i]], t[ids[j]]), `${m} ${s} ${ids[i]} ${t[ids[i]]} / ${ids[j]} ${t[ids[j]]}`);
        }
    }

    function test_cover_full_height_horizontal() {
        const c = Layouts.template("horizontal", cfg(), 960, 288, gu).cover;
        compare(c[1], 0);
        compare(c[3], 1);
    }

    function test_hidden_header_reflows() {
        const off = cfg(c => c.header.show = false);
        // horizontal: the text column re-centres in the whole height
        const h1 = Layouts.template("horizontal", cfg(), 540, 162, gu);
        const h0 = Layouts.template("horizontal", off, 540, 162, gu);
        verify(h0.title[1] < h1.title[1], `${h0.title} / ${h1.title}`);
        const mid = h0.title[1] + (h0.elapsed[1] + h0.elapsed[3] - h0.title[1]) / 2;
        fuzzyCompare(mid, 0.5, 1e-9);
        // vertical: the cover row starts at the top and grows
        const v1 = Layouts.template("vertical", cfg(), 300, 300, gu);
        const v0 = Layouts.template("vertical", off, 300, 300, gu);
        compare(v0.cover[1], 0);
        verify(v0.cover[3] > v1.cover[3]);
        // the hidden header still gets a box, for custom to start from
        verify(v0.header[3] > 0.02 && h0.header[3] > 0.02);
    }

    // inner px of the song block: the card minus the bars and the spacing
    function songW(innerW) {
        return (innerW - 16) * (1 - 0.45);
    }

    function test_cover_square_fills_height_up_to_half_width() {
        // 540x162 card: inner 512x134, the cover is the full inner height
        let r = Layouts.template("horizontal", cfg(), 512, 134, gu).cover;
        fuzzyCompare(Layouts.coverSquare(r, 512, 134)[2], 134, 1e-6);
        // 960x288 card: inner 932x260; half the song block (251.9) is the limit
        r = Layouts.template("horizontal", cfg(), 932, 260, gu).cover;
        fuzzyCompare(Layouts.coverSquare(r, 932, 260)[2], Math.min(260, 0.5 * songW(932)), 1e-6);
        // a narrow song block: half its width
        r = Layouts.template("horizontal", cfg(), 272, 172, gu).cover;
        fuzzyCompare(Layouts.coverSquare(r, 272, 172)[2], 0.5 * songW(272), 1e-6);
    }

    function test_text_grows_with_the_card() {
        // default 540x162 (inner 512x134): today's 16 px title, pinned
        const t0 = Layouts.template("horizontal", cfg(), 512, 134, gu).title;
        fuzzyCompare(t0[3] * 134, 16 / 0.75, 1e-6);
        // 960x288 (inner 932x260): x 260 / 134
        const t1 = Layouts.template("horizontal", cfg(), 932, 260, gu).title;
        fuzzyCompare(t1[3] * 260 / (t0[3] * 134), 260 / 134, 1e-6);
        // vertical goes by width: 300x300 (inner 272) stays at today's size
        const v = Layouts.template("vertical", cfg(), 272, 272, gu).title;
        fuzzyCompare(v[3] * 272, 16 / 0.75, 1e-6);
        // never below today's sizes on a small card that fits
        verify(Layouts.template("horizontal", cfg(), 400, 120, gu).title[3] * 120 >= 16 / 0.75 - 1e-6);
    }

    function test_scaled_column_fits() {
        const big = c => c.layout.seedTextSizes = { header: 30, title: 48, subtitle: 30, times: 24 };
        const ids = ["header", "title", "artist", "album", "elapsed", "total", "progress"];
        for (const c of [cfg(), cfg(big)])
            for (const s of [["horizontal", 932, 260], ["vertical", 272, 272]]) {
                const t = Layouts.template(s[0], c, s[1], s[2], gu);
                verify(t.header[1] >= 0 && t.elapsed[1] + t.elapsed[3] <= 1 + 1e-9, `${s} ${t.elapsed}`);
                for (let i = 0; i < ids.length; i++) for (let j = i + 1; j < ids.length; j++)
                    verify(!overlaps(t[ids[i]], t[ids[j]]), `${s} ${ids[i]} / ${ids[j]}`);
            }
    }

    function test_bars_side_and_ratio() {
        const left = Layouts.template("horizontal", cfg(c => c.bars.side = "left"), 540, 162, gu);
        verify(left.bars[0] < left.cover[0]);
        const t = Layouts.template("horizontal", cfg(c => c.bars.areaRatio = 0.3), 540, 162, gu);
        fuzzyCompare(t.bars[2], 0.3 * (540 - 16) / 540, 1e-6);
    }

    function test_seed_sizes_grow_title_box() {
        const plain = Layouts.template("horizontal", cfg(), 512, 134, gu).title;
        const seeded = Layouts.template("horizontal", cfg(c => c.layout.seedTextSizes.title = 24), 512, 134, gu).title;
        verify(seeded[3] > plain[3]);
        // the default boxes reproduce today's pixel sizes at the default card (inner 512x134)
        compare(Math.round(Layouts.textPx(plain, 134)), 16);
        // seeds grow with the card too
        const seededBig = Layouts.template("horizontal", cfg(c => c.layout.seedTextSizes.title = 24), 932, 260, gu).title;
        fuzzyCompare(seededBig[3] * 260, 24 / 0.75 * 260 / 134, 1e-6);
    }

    function test_resolve_fills_empty_and_bad_rects() {
        const c = cfg(c => {
            c.layout.mode = "custom";
            c.layout.title = [0.1, 0.1, 0.5, 0.2];
            c.layout.artist = [0.1, "x", 0.5, 0.2];
            c.layout.album = [0.1, 0.1];
        });
        const r = Layouts.resolve(c, 540, 162, gu);
        const t = Layouts.template("horizontal", c, 540, 162, gu);
        compare(r.mode, "custom");
        compare(r.rects.title, [0.1, 0.1, 0.5, 0.2]);
        for (const id of Layouts.ELEMENTS)
            if (id !== "title")
                compare(r.rects[id], t[id], id);
    }

    function test_resolve_fits_custom_rects_inside() {
        const c = cfg(c => {
            c.layout.mode = "custom";
            c.layout.cover = [0.9, 0.9, 0.5, 0.5];
            c.layout.title = [-0.2, 0.5, 1.5, 0.001];
        });
        const r = Layouts.resolve(c, 540, 162, gu).rects;
        fuzzyCompare(r.cover[0], 0.5, 1e-9);
        fuzzyCompare(r.cover[1], 0.5, 1e-9);
        compare(r.cover[2], 0.5);
        compare(r.title, [0, 0.5, 1, 0.02]);
    }

    function test_custom_rects_on_other_shapes() {
        const c = cfg(c => {
            c.layout.mode = "custom";
            c.layout.cover = [0, 0, 0.3, 1];
            c.layout.title = [0.35, 0.1, 0.6, 0.2];
        });
        const a = Layouts.resolve(c, 960, 288, gu).rects;
        const b = Layouts.resolve(c, 200, 200, gu).rects;
        compare(a.cover, b.cover);
        compare(a.title, b.title);
        const sq = Layouts.coverSquare(a.cover, 960, 288);
        compare(sq[2], Math.min(0.3 * 960, 288));
        fuzzyCompare(sq[0] + sq[2] / 2, 0.15 * 960, 1e-9);
        fuzzyCompare(sq[1] + sq[2] / 2, 144, 1e-9);
        const sq2 = Layouts.coverSquare(b.cover, 200, 200);
        compare(sq2[2], 60);
        fuzzyCompare(sq2[1], 70, 1e-9);
    }

    function test_visible_flags() {
        const v = Layouts.resolve(cfg(c => {
            c.album.show = false;
            c.controls.show = "never";
        }), 540, 162, gu).visible;
        compare(v.album, false);
        compare(v.controls, false);
        compare(v.title, true);
        compare(v.bars, true);
        // compact hides what it hid before (header, album, progress row)
        const cv = Layouts.resolve(cfg(), 540, 40, gu);
        compare(cv.mode, "compact");
        compare(cv.visible.header, false);
        compare(cv.visible.album, false);
        compare(cv.visible.progress, false);
        compare(cv.visible.elapsed, false);
        compare(cv.visible.total, false);
        compare(cv.visible.title, true);
        // migrated text sizes (seeds) don't turn compact into custom
        const cs = Layouts.resolve(cfg(c => c.layout.seedTextSizes.title = 20), 540, 40, gu);
        compare(cs.mode, "compact");
        for (const id of ["header", "album", "progress", "elapsed", "total"])
            compare(cs.visible[id], false, id);
        // custom at the same size: only the show flags count
        const cu = Layouts.resolve(cfg(c => c.layout.mode = "custom"), 540, 40, gu).visible;
        for (const id of ["header", "album", "progress", "elapsed", "total"])
            compare(cu[id], true, id);
        compare(Layouts.resolve(cfg(c => { c.layout.mode = "custom"; c.album.show = false; }), 540, 40, gu).visible.album, false);
    }

    function test_textPx() {
        compare(Layouts.textPx([0, 0, 1, 0.1], 200), 15);
        compare(Layouts.textPx([0, 0, 1, 0.01], 200), 6);
    }
}
