// SPDX-FileCopyrightText: 2026 MobaiLC
// SPDX-License-Identifier: GPL-3.0-or-later

.pragma library

// Where every card element goes. A rect is [x, y, w, h] as fractions of the
// card's inner area (inside panel.padding). Templates reproduce the fixed
// horizontal / vertical / compact looks; "custom" takes the user's rects and
// fills the missing ones from the template "auto" would pick. Sizes in are
// the card's inner size in px.

// draw order: later ones on top
var ELEMENTS = ["bars", "cover", "header", "title", "artist", "album",
                "elapsed", "total", "progress", "controls"];

const MIN = 0.02;
// today's default font sizes in px; a one-line box is font / 0.75 high
const DEFAULT_TEXT = { header: 12, title: 16, subtitle: 12, times: 11 };

function pickMode(cfg, widthPx, heightPx, gridUnit) {
    const m = (cfg.layout && cfg.layout.mode) || "auto";
    if (m !== "auto" && m !== "custom")
        return m;
    // sizes are inner; today's switch points are on the card's outer size
    const pad = 2 * (cfg.panel && cfg.panel.padding !== undefined ? cfg.panel.padding : 14);
    if (heightPx + pad < (gridUnit || 18) * 4.5)
        return "compact";
    return (widthPx + pad) / Math.max(1, heightPx + pad) < 1.3 ? "vertical" : "horizontal";
}

function textPx(rect, innerHeightPx) {
    return Math.max(6, rect[3] * innerHeightPx * 0.75);
}

function coverSquare(rect, innerW, innerH) {
    const w = rect[2] * innerW, h = rect[3] * innerH, side = Math.min(w, h);
    return [rect[0] * innerW + (w - side) / 2, rect[1] * innerH + (h - side) / 2, side];
}

// clamp into the card: w, h in [MIN, 1], then shift x, y back inside
function fit(r) {
    const w = Math.min(1, Math.max(MIN, r[2])), h = Math.min(1, Math.max(MIN, r[3]));
    return [Math.min(1 - w, Math.max(0, r[0])), Math.min(1 - h, Math.max(0, r[1])), w, h];
}

function valid(r) {
    return Array.isArray(r) && r.length === 4 && r.every(v => typeof v === "number" && isFinite(v));
}

function boxHeight(cfg, key) {
    const seed = ((cfg.layout || {}).seedTextSizes || {})[key];
    return (seed > 0 ? seed : DEFAULT_TEXT[key]) / 0.75;
}

// elapsed | progress | total in one row; times shrink on narrow columns
function timesRow(out, b, x, y, w, h) {
    const k = Math.min(1, w * 0.6 / (2 * b.timesW + 16 * b.f));
    const tw = b.timesW * k, gap = 8 * b.f * k;
    out.elapsed = [x, y, tw, h];
    out.progress = [x + tw + gap, y, w - 2 * (tw + gap), h];
    out.total = [x + w - tw, y, tw, h];
}

// header on top, then title / artist / album / (controls) / times centred in
// what's left, as today's text column; gaps grow with the text (b.f) and
// everything scales down if it can't fit.
// Without the header the rest re-centres in the whole height, as today; the
// header keeps a box at the top for custom to start from.
function textColumn(out, b, x, y, w, h, withHeader, inlineCtl) {
    const f = b.f;
    const top = withHeader ? [["header", b.header, 8 * f]] : [];
    if (!withHeader && !out.header)
        out.header = [x, y, w, Math.min(b.header, h * 0.25)];
    const group = [["title", b.title, 2 * f], ["artist", b.subtitle, 2 * f], ["album", b.subtitle, 2 * f]];
    if (inlineCtl)
        group.push(["controls", b.ctlH, 2 * f]);
    group.push(["", 0, 4 * f], ["times", b.times, 0]);
    const sum = rows => rows.reduce((s, r) => s + r[1] + r[2], 0);
    const k = Math.min(1, h / (sum(top) + sum(group)));
    let cy = y;
    const place = row => {
        if (row[0] === "times")
            timesRow(out, b, x, cy, w, row[1] * k);
        else if (row[0] === "controls")
            out.controls = [x, cy, Math.min(b.ctlW, w), row[1] * k];
        else if (row[0])
            out[row[0]] = [x, cy, w, row[1] * k];
        cy += (row[1] + row[2]) * k;
    };
    top.forEach(place);
    cy += (h - (sum(top) + sum(group)) * k) / 2;
    group.forEach(place);
}

function template(mode, cfg, widthPx, heightPx, gridUnit) {
    const W = Math.max(1, widthPx), H = Math.max(1, heightPx), gu = gridUnit || 18;
    const bars = cfg.bars || {}, panel = cfg.panel || {};
    const shown = id => !cfg[id] || cfg[id].show !== false;
    const barsShown = shown("bars"), coverShown = shown("cover"), headerShown = shown("header");
    const ratio = bars.areaRatio !== undefined ? bars.areaRatio : 0.45;
    const spacing = panel.spacing !== undefined ? panel.spacing : 16;
    const icon = Math.round(gu * 0.9);  // Kirigami's small icon size
    // text grows with the card from the default 540x162 (inner 512x134):
    // by height side by side, by width stacked; never below today's sizes
    const f = Math.min(2.5, Math.max(1, mode === "vertical" ? W / 512 : H / 134));
    const box = key => boxHeight(cfg, key) * f;
    const b = {
        f: f,
        header: box("header"), title: box("title"), subtitle: box("subtitle"), times: box("times"),
        // "00:00" in tabular figures is about 3 ems
        timesW: box("times") * 0.75 * 3,
        // Controls + ExtraControls row, see Card.qml
        ctlW: icon * 7.35, ctlH: icon * 1.25
    };
    const out = {};

    if (mode === "vertical") {
        const g = Math.min(spacing, H * 0.1);
        const barsH = (H - g) * ratio;
        const songH = barsShown ? H - g - barsH : H;
        out.bars = [0, H - barsH, W, barsH];
        const hH = Math.min(b.header, songH * 0.25);
        const rowY = headerShown ? hH + Math.min(8 * f, songH * 0.05) : 0;
        const rowH = songH - rowY;
        out.header = [0, 0, W, hH];
        const side = Math.min(rowH, W * 0.4), cg = Math.min(12, W * 0.05);
        out.cover = [0, rowY, side, rowH];
        out.controls = [0, rowY + (rowH - side) / 2, side, side];
        const tx = coverShown ? side + cg : 0;
        textColumn(out, b, tx, rowY, W - tx, rowH, false, !coverShown || side < gu * 3);
    } else {
        // horizontal and compact: song block and bars side by side
        const g = Math.min(spacing, W * 0.1);
        const barsW = (W - g) * ratio;
        const infoW = barsShown ? W - g - barsW : W;
        const left = bars.side === "left";
        const ix = barsShown && left ? barsW + g : 0;
        out.bars = [left ? 0 : W - barsW, 0, barsW, H];
        // horizontal: the cover takes the song block's full height, up to half
        // its width (text keeps the other half); compact keeps today's 0.4
        const side = Math.min(H, infoW * (mode === "compact" ? 0.4 : 0.5));
        if (mode === "compact") {
            const cg = Math.min(10, infoW * 0.03);
            const ctlW = Math.min(b.ctlW, infoW * 0.3), ctlH = Math.min(b.ctlH, H);
            out.cover = [ix, (H - side) / 2, side, side];
            out.controls = [ix + infoW - ctlW, (H - ctlH) / 2, ctlW, ctlH];
            const tx = coverShown ? ix + side + cg : ix;
            const tw = ix + infoW - ctlW - cg - tx;
            // title and artist centred; header, album and times (hidden in
            // compact) get the strips above and below, for custom to start from
            const k = Math.min(1, H * 0.7 / (b.title + 2 + b.subtitle));
            const gh = (b.title + 2 + b.subtitle) * k, strip = (H - gh) / 2;
            out.header = [tx, 0, tw, strip];
            out.title = [tx, strip, tw, b.title * k];
            out.artist = [tx, strip + (b.title + 2) * k, tw, b.subtitle * k];
            out.album = [tx, strip + gh, tw, strip / 2];
            timesRow(out, b, tx, strip + gh + strip / 2, tw, strip / 2);
        } else {
            const cg = Math.min(12, infoW * 0.05);
            out.cover = [ix, 0, side, H];
            out.controls = [ix, (H - side) / 2, side, side];
            const tx = coverShown ? ix + side + cg : ix;
            textColumn(out, b, tx, 0, ix + infoW - tx, H, headerShown, !coverShown || side < gu * 3);
        }
    }

    const res = {};
    for (const id of ELEMENTS) {
        const r = out[id];
        res[id] = fit([r[0] / W, r[1] / H, r[2] / W, r[3] / H]);
    }
    return res;
}

function resolve(cfg, widthPx, heightPx, gridUnit) {
    const layout = cfg.layout || {};
    const custom = layout.mode === "custom";
    const mode = pickMode(cfg, widthPx, heightPx, gridUnit);
    const rects = template(mode, cfg, widthPx, heightPx, gridUnit);
    if (custom)
        for (const id of ELEMENTS)
            if (valid(layout[id]))
                rects[id] = fit(layout[id]);
    const visible = {};
    // same rule as template(): only an explicit false hides
    for (const id of ELEMENTS)
        visible[id] = !cfg[id] || cfg[id].show !== false;
    visible.controls = !cfg.controls || cfg.controls.show !== "never";
    // compact templates hide what today's compact card hides
    if (!custom && mode === "compact")
        for (const id of ["header", "album", "progress", "elapsed", "total"])
            visible[id] = false;
    return { mode: custom ? "custom" : mode, rects: rects, visible: visible };
}
