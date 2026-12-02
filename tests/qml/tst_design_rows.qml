// SPDX-FileCopyrightText: 2026 MobaiLC
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtTest

// Which schema options DesignPage turns into form rows. A bad --port keeps
// the page from reaching any real helper.
TestCase {
    name: "DesignRows"

    function test_internal_options_have_no_row() {
        const c = Qt.createComponent("../../package/contents/ui/DesignPage.qml");
        if (c.status === Component.Error && /module "[^"]+" (is not installed|plugin "[^"]+" not found)/.test(c.errorString()))
            skip(c.errorString().trim());
        verify(c.status === Component.Ready, c.errorString());
        const page = createTemporaryObject(c, this, { commandLine: ["qml", "--port", "bad"], tab: "options" });
        verify(page);
        page.schema = {
            groups: [{ id: "a", tab: "options", label: "A" }],
            options: [
                { key: "a.normal", group: "a", type: "bool" },
                { key: "a.rect", group: "a", type: "bool", internal: true },
            ],
        };
        compare(page.rows.filter(r => r.kind === "option").map(r => r.key), ["a.normal"]);
        verify(page.shown(page.schema.options[0]));
        verify(!page.shown(page.schema.options[1]));
    }
}
