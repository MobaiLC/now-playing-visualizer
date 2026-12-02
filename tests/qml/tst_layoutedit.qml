// SPDX-FileCopyrightText: 2026 MobaiLC
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtTest
import "../../package/contents/ui/layoutedit.js" as Edit

TestCase {
    name: "LayoutEdit"

    function base() { return { a: [0.2, 0.2, 0.3, 0.3], b: [0.6, 0.1, 0.2, 0.2] }; }

    function test_move_clamps_to_card() {
        const r = Edit.move(base(), "a", 2, 2, false).a;
        compare(r[0] + r[2], 1);
        compare(r[1] + r[3], 1);
        const l = Edit.move(base(), "a", -2, -2, false).a;
        compare(l[0], 0);
        compare(l[1], 0);
    }

    function test_resize_respects_minimum() {
        const s = Edit.resize(base(), "a", "br", -1, -1, false).a;
        fuzzyCompare(s[2], 0.02, 1e-9);
        fuzzyCompare(s[3], 0.02, 1e-9);
        compare(s[0], 0.2);
        const t = Edit.resize(base(), "a", "tl", 1, 1, false).a;
        fuzzyCompare(t[0] + t[2], 0.5, 1e-9);
        fuzzyCompare(t[2], 0.02, 1e-9);
    }

    function test_snap_to_grid_and_edges() {
        const rs = { a: [0.013, 0.2, 0.1, 0.1], b: [0.2, 0.5, 0.3, 0.1] };
        fuzzyCompare(Edit.move(rs, "a", 0, 0, true).a[0], 0.01, 1e-9);
        compare(Edit.move(rs, "a", 0, 0, false).a[0], 0.013);
        // next to b's right edge (0.5), at 0.51
        const q = { a: [0.51, 0.0, 0.1, 0.1], b: [0.2, 0.5, 0.3, 0.1] };
        fuzzyCompare(Edit.move(q, "a", 0, 0, true).a[0], 0.5, 1e-9);
        // right edge to the card edge
        const e = Edit.move({ a: [0.895, 0.2, 0.1, 0.1] }, "a", 0, 0, true).a;
        fuzzyCompare(e[0] + e[2], 1, 1e-9);
    }

    function test_setField_clamps() {
        const r = Edit.setField({ a: [0.2, 0.2, 0.3, 0.3] }, "a", "w", 1.5).a;
        fuzzyCompare(r[2], 0.8, 1e-9);
        const m = Edit.setField({ a: [0.2, 0.2, 0.3, 0.3] }, "a", "x", 0.9).a;
        fuzzyCompare(m[0], 0.7, 1e-9);
        compare(m[2], 0.3);
    }

    function test_seed_custom_has_all_ten() {
        const s = Edit.seedCustom({ layout: { mode: "auto" } }, 500, 150, 18);
        compare(Object.keys(s).length, 10);
        for (const k in s)
            compare(s[k].length, 4);
    }

    function test_seed_follows_mode() {
        const auto = Edit.seedCustom({ layout: { mode: "auto" } }, 500, 150, 18);
        const vert = Edit.seedCustom({ layout: { mode: "vertical" } }, 500, 150, 18);
        verify(JSON.stringify(auto) !== JSON.stringify(vert));
        const cust = Edit.seedCustom({ layout: { mode: "custom", title: [0.1, 0.2, 0.3, 0.1] } }, 500, 150, 18);
        compare(JSON.stringify(cust.title), JSON.stringify([0.1, 0.2, 0.3, 0.1]));
        compare(Object.keys(cust).length, 10);
    }

    function test_resize_tl_keeps_br_fixed() {
        const r = Edit.resize(base(), "a", "tl", -0.1, -0.05, false).a;
        fuzzyCompare(r[0] + r[2], 0.5, 1e-9);
        fuzzyCompare(r[1] + r[3], 0.5, 1e-9);
        fuzzyCompare(r[0], 0.1, 1e-9);
    }

    function test_inputs_not_mutated() {
        const rs = base(), copy = JSON.stringify(rs);
        Edit.move(rs, "a", 0.1, 0.1, true);
        Edit.resize(rs, "a", "br", 0.1, 0.1, true);
        Edit.setField(rs, "a", "x", 0.5);
        compare(JSON.stringify(rs), copy);
    }
}
