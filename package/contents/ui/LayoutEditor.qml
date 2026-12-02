// SPDX-FileCopyrightText: 2026 MobaiLC
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import "tr.js" as Tr
import "layouts.js" as Layouts
import "layoutedit.js" as Edit

// The Layout tab of DesignPage: a preview of the card, drawn at the real
// card's size and scaled to fit (template text grows with the card, so only
// the real size shows the real layout), with a box over every element; drag a box to move it, a corner to resize it
// (Shift: no snapping). The list shows and hides elements, the fields set the
// selected one in %. Every write goes through page.s(), so Undo, Apply and
// Cancel work as for any other option. The maths is in layoutedit.js.
ColumnLayout {
    id: editor

    property var page
    // the real card's size in px
    property size cardSize: Qt.size(540, 162)
    property string selected: "title"

    readonly property real gu: Kirigami.Units.gridUnit
    readonly property real pad: page.g("panel.padding", 14)
    readonly property real innerW: Math.max(0, preview.width - 2 * pad)
    readonly property real innerH: Math.max(0, preview.height - 2 * pad)
    // preview px per card px; handles and borders divide by it to keep their size
    readonly property real k: Math.max(0.01, frame.fit)
    // same as the preview card's layoutResult; computed here so it doesn't
    // wait for the card, which needs the whole config
    readonly property var result: Layouts.resolve(page.d, innerW, innerH, gu)
    readonly property var rects: result.rects
    readonly property bool hasCustom: Layouts.ELEMENTS.some(id => page.g("layout." + id, []).length === 4)
    readonly property var labels: ({
        cover: Tr.tr("Cover"), header: Tr.tr("Header"), title: Tr.tr("Title"), artist: Tr.tr("Artist"),
        album: Tr.tr("Album / source"), progress: Tr.tr("Progress bar"), elapsed: Tr.tr("Elapsed time"),
        total: Tr.tr("Total time"), controls: Tr.tr("Controls"), bars: Tr.tr("Bars")
    })
    readonly property var controlsModes: ["hover", "always", "never"]

    // rects at the start of a drag: every step is measured from there, so
    // snapping can't make the element stick
    property var dragBase: null

    function edit(next) {
        const seed = Edit.seedCustom(page.d, innerW, innerH, gu);
        const ch = Edit.changes(page.d, seed, result.visible, selected, next[selected]);
        for (const k in ch)
            page.s(k, ch[k]);
    }
    // dx, dy: fractions of the inner card; snap unless false
    function moveSelected(dx, dy, snap) {
        edit(Edit.move(dragBase || rects, selected, dx, dy, snap !== false));
    }
    // element a press on box `id` at (px, py) in card px selects: the selected
    // one keeps it; otherwise anything beats controls, whose template rect
    // sits on the cover
    function pick(id, px, py) {
        if (id === selected || id !== "controls")
            return id;
        const fx = (px - pad) / innerW, fy = (py - pad) / innerH;
        return Layouts.ELEMENTS.find(k => k !== "controls" && result.visible[k]
            && fx >= rects[k][0] && fx <= rects[k][0] + rects[k][2]
            && fy >= rects[k][1] && fy <= rects[k][1] + rects[k][3]) || id;
    }
    function resizeSelected(corner, dx, dy, snap) {
        edit(Edit.resize(dragBase || rects, selected, corner, dx, dy, snap !== false));
    }
    function toggleShown(id) {
        if (id === "controls") {
            const i = controlsModes.indexOf(page.g("controls.show", "hover"));
            page.s("controls.show", controlsModes[(i + 1) % controlsModes.length]);
        } else {
            page.s(id + ".show", !page.g(id + ".show", true));
        }
    }
    function resetToTemplate() {
        for (const id of Layouts.ELEMENTS)
            page.s("layout." + id, []);
        for (const k of Edit.SEEDS)
            page.s("layout.seedTextSizes." + k, 0);
        page.s("layout.mode", "auto");
    }

    RowLayout {
        QQC2.Label {
            text: Tr.tr("Starting layout:")
        }
        QQC2.ComboBox {
            id: tpl
            textRole: "text"
            valueRole: "value"
            model: [
                { text: Tr.trc("starting layout", "Automatic"), value: "auto" },
                { text: Tr.tr("Horizontal"), value: "horizontal" },
                { text: Tr.tr("Vertical"), value: "vertical" },
                { text: Tr.tr("Compact"), value: "compact" },
                { text: Tr.tr("Custom"), value: "custom" }
            ]
            Binding on currentIndex {
                value: tpl.indexOfValue(editor.page.g("layout.mode", "auto"))
            }
            // Custom only once there is something custom to show
            delegate: QQC2.ItemDelegate {
                required property var modelData
                required property int index
                width: ListView.view ? ListView.view.width : implicitWidth
                text: modelData.text
                highlighted: tpl.highlightedIndex === index
                enabled: modelData.value !== "custom" || editor.hasCustom
            }
            onActivated: {
                if (currentValue !== "custom" || editor.hasCustom)
                    editor.page.s("layout.mode", currentValue);
                else  // picked with the keyboard: put it back
                    currentIndex = indexOfValue(editor.page.g("layout.mode", "auto"));
            }
        }
        QQC2.Button {
            text: Tr.tr("Reset to template")
            icon.name: "edit-reset"
            onClicked: editor.resetToTemplate()
        }
    }

    // ---- preview ------------------------------------------------------------
    Item {
        Layout.fillWidth: true
        Layout.preferredHeight: frame.height

        Item {
            id: frame
            readonly property real fit: Math.min(parent.width / preview.width, editor.gu * 14 / preview.height)
            anchors.horizontalCenter: parent.horizontalCenter
            width: preview.width * fit
            height: preview.height * fit

            Item {
                id: preview
                width: Math.max(1, editor.cardSize.width)
                height: Math.max(1, editor.cardSize.height)
                scale: frame.fit
                transformOrigin: Item.TopLeft

                Loader {
                    anchors.fill: parent
                    active: editor.visible && editor.page.d.panel !== undefined
                    sourceComponent: Card {
                        cfg: editor.page.toQtDeep(editor.page.d)
                        media: editor.page.previewMedia
                        showProgress: true
                        positionMs: 74000
                        lengthMs: 196000
                        barValues: editor.page.previewBars
                        interactive: false
                    }
                }

                // one box per shown element, in draw order: later ones on top
                Repeater {
                    model: Layouts.ELEMENTS
                    delegate: Rectangle {
                        required property string modelData
                        readonly property var r: editor.rects[modelData]
                        readonly property bool current: editor.selected === modelData
                        objectName: "box_" + modelData
                        z: current ? 1 : 0
                        visible: editor.result.visible[modelData]
                        x: editor.pad + r[0] * editor.innerW
                        y: editor.pad + r[1] * editor.innerH
                        width: r[2] * editor.innerW
                        height: r[3] * editor.innerH
                        color: current ? Qt.alpha(Kirigami.Theme.highlightColor, 0.18) : "transparent"
                        border.width: (current ? 2 : 1) / editor.k
                        border.color: current ? Kirigami.Theme.highlightColor : Qt.alpha("white", 0.35)
                        DragArea {
                            anchors.fill: parent
                            space: preview
                            innerW: editor.innerW
                            innerH: editor.innerH
                            cursorShape: Qt.SizeAllCursor
                            onPicked: (x, y) => editor.selected = editor.pick(parent.modelData, x, y)
                            onBegun: editor.dragBase = editor.rects
                            onDragged: (dx, dy, snap) => editor.moveSelected(dx, dy, snap)
                            onEnded: editor.dragBase = null
                        }
                    }
                }

                // corner handles of the selected element
                Repeater {
                    model: editor.result.visible[editor.selected] ? ["tl", "tr", "bl", "br"] : []
                    delegate: Rectangle {
                        required property string modelData
                        readonly property var r: editor.rects[editor.selected]
                        z: 2
                        width: editor.gu * 0.6 / editor.k
                        height: width
                        radius: width / 4
                        border.width: 1 / editor.k
                        x: editor.pad + (modelData[1] === "l" ? r[0] : r[0] + r[2]) * editor.innerW - width / 2
                        y: editor.pad + (modelData[0] === "t" ? r[1] : r[1] + r[3]) * editor.innerH - height / 2
                        color: Kirigami.Theme.highlightColor
                        border.color: "white"
                        DragArea {
                            anchors.fill: parent
                            anchors.margins: -4 / editor.k
                            space: preview
                            innerW: editor.innerW
                            innerH: editor.innerH
                            cursorShape: parent.modelData === "tl" || parent.modelData === "br" ? Qt.SizeFDiagCursor : Qt.SizeBDiagCursor
                            onBegun: editor.dragBase = editor.rects
                            onDragged: (dx, dy, snap) => editor.resizeSelected(parent.modelData, dx, dy, snap)
                            onEnded: editor.dragBase = null
                        }
                    }
                }
            }
        }
    }

    // picked: the press point in `space`. A drag starts (begun) only past the
    // platform's drag distance, so a click never moves anything; dragged gives
    // the offset from the press point in fractions of the inner card, Shift
    // held: no snapping. (An inline component can't see editor's ids.)
    component DragArea: MouseArea {
        property Item space
        property real innerW: 1
        property real innerH: 1
        property point start
        property point startScene
        property bool dragging: false
        signal picked(real x, real y)
        signal begun()
        signal dragged(real dx, real dy, bool snap)
        signal ended()
        onPressed: mouse => {
            start = mapToItem(space, mouse.x, mouse.y);
            startScene = mapToItem(null, mouse.x, mouse.y);
            dragging = false;
            picked(start.x, start.y);
        }
        onPositionChanged: mouse => {
            const q = mapToItem(null, mouse.x, mouse.y);
            if (!dragging) {
                if (Math.hypot(q.x - startScene.x, q.y - startScene.y) < Qt.styleHints.startDragDistance)
                    return;
                dragging = true;
                begun();
            }
            const p = mapToItem(space, mouse.x, mouse.y);
            dragged((p.x - start.x) / innerW, (p.y - start.y) / innerH, !(mouse.modifiers & Qt.ShiftModifier));
        }
        onReleased: ended()
        onCanceled: ended()
    }

    QQC2.Label {
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
        opacity: 0.7
        font.pointSize: Kirigami.Theme.smallFont.pointSize
        text: Tr.tr("Drag an element to move it, or a corner to resize it. Hold Shift to place it freely.")
    }

    // ---- element list and the selected element's fields ---------------------
    RowLayout {
        Layout.fillWidth: true
        spacing: Kirigami.Units.largeSpacing

        ColumnLayout {
            Layout.alignment: Qt.AlignTop
            spacing: 0
            Repeater {
                model: ["cover", "header", "title", "artist", "album", "progress", "elapsed", "total", "controls", "bars"]
                delegate: RowLayout {
                    required property string modelData
                    readonly property bool isControls: modelData === "controls"
                    readonly property var show: editor.page.g(modelData + ".show", isControls ? "hover" : true)
                    QQC2.ToolButton {
                        icon.name: parent.show === false || parent.show === "never" ? "view-hidden" : "view-visible"
                        display: QQC2.AbstractButton.IconOnly
                        text: parent.isControls ? Tr.tr("On hover, always or never") : Tr.tr("Show or hide")
                        QQC2.ToolTip.text: text
                        QQC2.ToolTip.visible: hovered
                        onClicked: editor.toggleShown(parent.modelData)
                    }
                    QQC2.ItemDelegate {
                        Layout.fillWidth: true
                        text: editor.labels[parent.modelData] + (!parent.isControls ? ""
                            : parent.show === "always" ? " " + Tr.tr("(always)")
                            : parent.show === "never" ? " " + Tr.tr("(never)") : " " + Tr.tr("(on hover)"))
                        highlighted: editor.selected === parent.modelData
                        // greyed out while hidden, by its flag or by the template
                        opacity: editor.result.visible[parent.modelData] ? 1 : 0.5
                        onClicked: editor.selected = parent.modelData
                    }
                }
            }
        }

        GridLayout {
            Layout.alignment: Qt.AlignTop
            columns: 2
            QQC2.Label {
                Layout.columnSpan: 2
                text: Tr.tr("Selected: %1", editor.labels[editor.selected])
                font.bold: true
            }
            Repeater {
                model: [Tr.tr("X"), Tr.tr("Y"), Tr.tr("W"), Tr.tr("H")]
                delegate: RowLayout {
                    required property string modelData
                    required property int index
                    QQC2.Label {
                        text: parent.modelData
                        Layout.minimumWidth: editor.gu
                    }
                    QQC2.SpinBox {
                        id: field
                        from: parent.index < 2 ? 0 : 2
                        to: 100
                        editable: true
                        textFromValue: (v, locale) => v + " %"
                        valueFromText: (text, locale) => parseInt(text)
                        Binding on value {
                            value: Math.round(editor.rects[editor.selected][field.parent.index] * 100)
                        }
                        onValueModified: editor.edit(Edit.setField(editor.rects, editor.selected, "xywh"[parent.index], value / 100))
                    }
                }
            }
        }
    }
}
