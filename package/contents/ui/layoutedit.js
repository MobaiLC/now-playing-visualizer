// SPDX-FileCopyrightText: 2026 MobaiLC
// SPDX-License-Identifier: GPL-3.0-or-later

.pragma library
.import "layouts.js" as Layouts

// Maths behind the Layout tab's drag, resize and numeric edits. Rects are
// [x, y, w, h] fractions of the card's inner area; every function returns a
// new object and leaves its input alone.

const MIN = 0.02, GRID = 0.01, SNAP = 0.015;

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

function with_(rects, id, r) {
    const out = Object.assign({}, rects);
    out[id] = r;
    return out;
}

// edge coordinates of the other rects on one axis (i = 0 for x, 1 for y)
function edgesOf(rects, id, i) {
    const e = [];
    for (const k in rects)
        if (k !== id)
            e.push(rects[k][i], rects[k][i] + rects[k][i + 2]);
    return e;
}

// shift that puts one of the coordinates on an edge of another rect within
// SNAP, else on the grid; 0 when snap is off. The card edges 0 and 1 are grid
// points, so they snap through the grid.
function snapDelta(coords, edges, snap) {
    if (!snap)
        return 0;
    for (const targets of [edges, null]) {
        let best = null;
        for (const c of coords)
            for (const t of targets || [Math.round(c / GRID) * GRID])
                if (Math.abs(t - c) <= SNAP + 1e-9 && (best === null || Math.abs(t - c) < Math.abs(best)))
                    best = t - c;
        if (best !== null)
            return best;
    }
    return 0;
}

function move(rects, id, dx, dy, snap) {
    const r = rects[id], x = r[0] + dx, y = r[1] + dy;
    const sx = snapDelta([x, x + r[2]], edgesOf(rects, id, 0), snap);
    const sy = snapDelta([y, y + r[3]], edgesOf(rects, id, 1), snap);
    return with_(rects, id, [clamp(x + sx, 0, 1 - r[2]), clamp(y + sy, 0, 1 - r[3]), r[2], r[3]]);
}

function resize(rects, id, corner, dx, dy, snap) {
    const r = rects[id];
    let l = r[0], t = r[1], rt = r[0] + r[2], b = r[1] + r[3];
    const ex = edgesOf(rects, id, 0), ey = edgesOf(rects, id, 1);
    const sx = v => v + snapDelta([v], ex, snap), sy = v => v + snapDelta([v], ey, snap);
    if (corner[1] === "l")
        l = clamp(sx(l + dx), 0, rt - MIN);
    else
        rt = clamp(sx(rt + dx), l + MIN, 1);
    if (corner[0] === "t")
        t = clamp(sy(t + dy), 0, b - MIN);
    else
        b = clamp(sy(b + dy), t + MIN, 1);
    return with_(rects, id, [l, t, rt - l, b - t]);
}

function setField(rects, id, field, value) {
    const r = rects[id].slice(), i = "xywh".indexOf(field);
    const v = Number(value);
    if (i < 0 || !isFinite(v))
        return Object.assign({}, rects);
    r[i] = i < 2 ? clamp(v, 0, 1 - r[i + 2]) : clamp(v, MIN, 1 - r[i - 2]);
    return with_(rects, id, r);
}

function seedCustom(cfg, widthPx, heightPx, gridUnit) {
    // resolve gives the template rects, or the saved custom ones with gaps filled
    const rects = Layouts.resolve(cfg, widthPx, heightPx, gridUnit).rects, out = {};
    for (const id of Layouts.ELEMENTS)
        out[id] = rects[id].slice();
    return out;
}

const SEEDS = ["header", "title", "subtitle", "times"];

// What one edit writes, as { path: value } for DesignPage.s(). The first edit
// away from a template (or from a custom layout still sized by migrated text
// seeds) also switches to custom, seeded with `seed` (what the card shows now),
// with the text seeds dropped: the rects carry the sizes from then on.
// `visible` is the current resolve().visible: compact hides some elements
// without their show flag, so those get show = false or custom would bring them back.
function changes(cfg, seed, visible, id, rect) {
    const out = {}, layout = cfg.layout || {}, seeds = layout.seedTextSizes || {};
    if (layout.mode !== "custom" || SEEDS.some(k => seeds[k] > 0)) {
        out["layout.mode"] = "custom";
        for (const k of Layouts.ELEMENTS) {
            out["layout." + k] = seed[k];
            if (!visible[k] && cfg[k] && cfg[k].show === true)
                out[k + ".show"] = false;
        }
        for (const k of SEEDS)
            out["layout.seedTextSizes." + k] = 0;
    }
    out["layout." + id] = rect;
    return out;
}
