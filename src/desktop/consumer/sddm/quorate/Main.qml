// Quorate sign-in screen for SDDM (Qt 6 greeter).
// The quorum-ring wallpaper, a glass card on the left with the mark, the clock, the person to sign in, their
// password and the session; power buttons at the bottom right; the server's status line when Quorate reports one.
// Plain QtQuick and QtQuick.Controls only, so it renders with or without GPU acceleration.
// Keyboard: Tab moves through everything, Enter signs in, Escape clears the password; every control has an
// accessible name, and focus is always visible.
// SPDX-License-Identifier: MIT
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: root
    width: 1920
    height: 1080
    color: config.backgroundColor || "#0B0E14"

    // Scale with the screen: designed at 1080 px high, never smaller than 85 %.
    readonly property real s: Math.max(0.85, Math.min(width / 1920, height / 1080) * 1.0)
    readonly property string fontFamily: config.font || "Inter"
    readonly property color accent: config.accent || "#7C5CFF"
    readonly property color accent2: config.accent2 || "#22D3EE"
    readonly property color text: "#E6EAF2"
    readonly property color muted: "#8A94A8"
    readonly property color danger: "#F87171"
    readonly property color warning: "#FBBF24"
    readonly property color success: "#34D399"
    readonly property color glass: Qt.rgba(20 / 255, 25 / 255, 36 / 255, 0.74)
    readonly property color hairline: Qt.rgba(1, 1, 1, 0.09)
    readonly property bool use24: config.clock24 === "true" ? true : config.clock24 === "false" ? false
                                : Qt.locale().timeFormat(Locale.ShortFormat).indexOf("AP") === -1
                                  && Qt.locale().timeFormat(Locale.ShortFormat).indexOf("ap") === -1

    property int userIndex: userModel.lastIndex >= 0 ? userModel.lastIndex : 0
    property string userName: users.currentItem ? users.currentItem.userName : (userModel.lastUser || "")
    property string userRealName: users.currentItem ? users.currentItem.realName : ""
    property bool userNeedsPassword: users.currentItem ? users.currentItem.needsPassword : true
    property int sessionIndex: sessionModel.lastIndex >= 0 ? sessionModel.lastIndex : 0
    property string message: ""
    property bool busy: false

    // The server's status line (optional; see theme.conf).
    property string serverLine: ""
    property string serverLevel: "unknown"
    function readServer() {
        if (config.showServerStatus === "false") return;
        const x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            try {
                const s = JSON.parse(x.responseText);
                const h = String(s.health || "").toLowerCase();
                root.serverLevel = (h === "ok" || h === "healthy") ? "ok"
                                 : (h === "warning" || h === "degraded") ? "warning"
                                 : (h === "error" || h === "down" || h === "critical") ? "error" : "unknown";
                root.serverLine = s.health_text || (root.serverLevel === "ok" ? "Everything is running"
                                 : root.serverLevel === "warning" ? "Something needs attention"
                                 : root.serverLevel === "error" ? "Something is not working" : "");
            } catch (e) {
                root.serverLine = "";
            }
        };
        try {
            x.open("GET", "file:///run/quorate/summary.json");
            x.send();
        } catch (e) {
            root.serverLine = "";
        }
    }

    function signIn() {
        if (busy || userName === "") return;
        message = "";
        busy = true;
        sddm.login(userName, password.text, sessionIndex);
    }

    Connections {
        target: sddm
        function onLoginFailed() {
            root.busy = false;
            root.message = "That password didn't work. Try again.";
            password.selectAll();
            password.forceActiveFocus();
        }
        function onLoginSucceeded() {
            root.message = "";
        }
        function onInformationMessage(msg) {
            root.message = msg;
        }
    }

    // ---------------------------------------------------------------------------------------------- backdrop
    Image {
        id: wallpaper
        anchors.fill: parent
        source: config.background ? (String(config.background).indexOf("/") === 0 ? "file://" + config.background
                                                                                  : config.background) : ""
        fillMode: Image.PreserveAspectCrop
        asynchronous: false
        smooth: true
        sourceSize.width: Math.min(3840, root.width * 1.5)
    }
    // A soft darkening toward the card so the text never fights the picture.
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0.0; color: Qt.rgba(11 / 255, 14 / 255, 20 / 255, 0.62) }
            GradientStop { position: 0.45; color: Qt.rgba(11 / 255, 14 / 255, 20 / 255, 0.18) }
            GradientStop { position: 1.0; color: Qt.rgba(11 / 255, 14 / 255, 20 / 255, 0.0) }
        }
    }

    // ---------------------------------------------------------------------------------------------- the card
    Rectangle {
        id: card
        width: Math.round(440 * root.s)
        height: content.implicitHeight + Math.round(48 * root.s) * 2
        x: Math.round(Math.max(48 * root.s, root.width * 0.085))
        anchors.verticalCenter: parent.verticalCenter
        radius: Math.round(22 * root.s)
        color: root.glass
        border.width: 1
        border.color: root.hairline

        // A whisper of the brand gradient along the top edge.
        Rectangle {
            anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: parent.radius; rightMargin: parent.radius }
            height: Math.max(1, Math.round(2 * root.s))
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0) }
                GradientStop { position: 0.3; color: root.accent }
                GradientStop { position: 0.7; color: root.accent2 }
                GradientStop { position: 1; color: Qt.rgba(root.accent2.r, root.accent2.g, root.accent2.b, 0) }
            }
            opacity: 0.85
        }

        ColumnLayout {
            id: content
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: Math.round(48 * root.s) }
            spacing: Math.round(20 * root.s)

            // Mark and name
            RowLayout {
                spacing: Math.round(14 * root.s)
                Image {
                    source: "assets/quorate-mark.svg"
                    sourceSize: Qt.size(Math.round(44 * root.s), Math.round(44 * root.s))
                    Layout.preferredWidth: Math.round(44 * root.s)
                    Layout.preferredHeight: Math.round(44 * root.s)
                    Accessible.ignored: true
                }
                Text {
                    text: "Quorate"
                    color: root.text
                    font.family: root.fontFamily
                    font.pixelSize: Math.round(28 * root.s)
                    font.weight: Font.DemiBold
                    font.letterSpacing: -0.5 * root.s
                    Accessible.role: Accessible.Heading
                    Accessible.name: "Quorate"
                }
            }

            // Clock
            ColumnLayout {
                spacing: Math.round(2 * root.s)
                Layout.topMargin: Math.round(10 * root.s)
                Text {
                    id: time
                    color: root.text
                    font.family: root.fontFamily
                    font.pixelSize: Math.round(76 * root.s)
                    font.weight: Font.Light
                    font.letterSpacing: -2 * root.s
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }
                Text {
                    id: date
                    color: root.muted
                    font.family: root.fontFamily
                    font.pixelSize: Math.round(17 * root.s)
                }
                RowLayout {
                    visible: root.serverLine !== ""
                    spacing: Math.round(8 * root.s)
                    Layout.topMargin: Math.round(6 * root.s)
                    Rectangle {
                        Layout.preferredWidth: Math.round(8 * root.s)
                        Layout.preferredHeight: Math.round(8 * root.s)
                        radius: width / 2
                        color: root.serverLevel === "ok" ? root.success : root.serverLevel === "warning" ? root.warning
                             : root.serverLevel === "error" ? root.danger : root.muted
                    }
                    Text {
                        text: sddm.hostName + "  ·  " + root.serverLine
                        color: root.muted
                        font.family: root.fontFamily
                        font.pixelSize: Math.round(14 * root.s)
                        Accessible.role: Accessible.StaticText
                        Accessible.name: "Server " + sddm.hostName + ": " + root.serverLine
                    }
                }
                Timer {
                    interval: 1000; running: true; repeat: true; triggeredOnStart: true
                    onTriggered: {
                        const now = new Date();
                        time.text = Qt.formatTime(now, root.use24 ? "HH:mm" : "h:mm");
                        date.text = Qt.formatDate(now, "dddd, d MMMM");
                    }
                }
            }

            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: root.hairline; Layout.topMargin: Math.round(4 * root.s) }

            // Who is signing in
            ListView {
                id: users
                Layout.fillWidth: true
                Layout.preferredHeight: Math.round(64 * root.s)
                orientation: ListView.Horizontal
                spacing: Math.round(10 * root.s)
                model: userModel
                currentIndex: root.userIndex
                clip: true
                interactive: contentWidth > width
                keyNavigationEnabled: true
                activeFocusOnTab: count > 1
                highlightFollowsCurrentItem: true
                Accessible.role: Accessible.List
                Accessible.name: "People who can sign in"
                KeyNavigation.tab: password
                delegate: Item {
                    id: person
                    required property int index
                    required property string name
                    required property string realName
                    required property string icon
                    required property bool needsPassword
                    readonly property string userName: name
                    readonly property bool selected: ListView.isCurrentItem
                    readonly property string label: realName !== "" ? realName : name
                    // The selected person shows their full name; the others only their picture.
                    width: selected ? Math.min(users.width, avatar.width + nameCol.implicitWidth + Math.round(30 * root.s))
                                    : avatar.width + Math.round(12 * root.s)
                    height: users.height
                    Accessible.role: Accessible.ListItem
                    Accessible.name: label
                    Behavior on width { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }

                    Rectangle {
                        anchors.fill: parent
                        radius: height / 2
                        color: person.selected ? Qt.rgba(1, 1, 1, 0.06) : "transparent"
                        border.width: person.selected && users.activeFocus ? 2 : 0
                        border.color: root.accent2
                    }
                    Item {
                        id: avatar
                        width: Math.round(52 * root.s); height: width
                        anchors.left: parent.left
                        anchors.leftMargin: Math.round(6 * root.s)
                        anchors.verticalCenter: parent.verticalCenter
                        Rectangle {                                // initials when there is no picture
                            anchors.fill: parent
                            radius: width / 2
                            gradient: Gradient {
                                GradientStop { position: 0; color: root.accent }
                                GradientStop { position: 1; color: root.accent2 }
                            }
                            visible: face.status !== Image.Ready
                            Text {
                                anchors.centerIn: parent
                                text: person.label.substring(0, 1).toUpperCase()
                                color: "#FFFFFF"
                                font.family: root.fontFamily
                                font.pixelSize: Math.round(22 * root.s)
                                font.weight: Font.DemiBold
                            }
                        }
                        Image {
                            id: face
                            anchors.fill: parent
                            source: person.icon ? (person.icon.indexOf("/") === 0 ? "file://" + person.icon : person.icon) : ""
                            fillMode: Image.PreserveAspectCrop
                            visible: false
                            sourceSize: Qt.size(width * 2, height * 2)
                        }
                        // The picture, drawn round with a Canvas clip: no shader effects needed, so it also works
                        // without GPU acceleration.
                        Canvas {
                            id: round
                            anchors.fill: parent
                            visible: face.status === Image.Ready
                            property string src: face.source
                            onSrcChanged: if (src !== "") loadImage(src)
                            onImageLoaded: requestPaint()
                            onPaint: {
                                const ctx = getContext("2d");
                                ctx.reset();
                                if (!isImageLoaded(src)) return;
                                ctx.save();
                                ctx.beginPath();
                                ctx.arc(width / 2, height / 2, width / 2, 0, 2 * Math.PI);
                                ctx.closePath();
                                ctx.clip();
                                ctx.drawImage(src, 0, 0, width, height);
                                ctx.restore();
                            }
                        }
                        Rectangle {
                            anchors.fill: parent
                            radius: width / 2
                            color: "transparent"
                            border.width: Math.max(1, Math.round(2 * root.s))
                            border.color: person.selected ? root.accent2 : Qt.rgba(1, 1, 1, 0.18)
                        }
                    }
                    ColumnLayout {
                        id: nameCol
                        visible: person.selected
                        anchors.left: avatar.right
                        anchors.leftMargin: Math.round(14 * root.s)
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 0
                        Text {
                            text: person.label
                            color: root.text
                            font.family: root.fontFamily
                            font.pixelSize: Math.round(19 * root.s)
                            font.weight: Font.DemiBold
                            elide: Text.ElideRight
                            Layout.maximumWidth: users.width - avatar.width - Math.round(50 * root.s)
                        }
                        Text {
                            visible: person.realName !== "" && person.realName.toLowerCase() !== person.name.toLowerCase()
                            text: person.name
                            color: root.muted
                            font.family: root.fontFamily
                            font.pixelSize: Math.round(13 * root.s)
                        }
                    }
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            users.currentIndex = person.index;
                            password.forceActiveFocus();
                        }
                    }
                }
            }

            // Password
            TextField {
                id: password
                Layout.fillWidth: true
                Layout.preferredHeight: Math.round(52 * root.s)
                visible: root.userNeedsPassword
                focus: true
                echoMode: reveal.checked ? TextInput.Normal : TextInput.Password
                passwordCharacter: "●"
                placeholderText: "Password"
                placeholderTextColor: root.muted
                color: root.text
                selectionColor: root.accent
                selectedTextColor: "#FFFFFF"
                font.family: root.fontFamily
                font.pixelSize: Math.round(17 * root.s)
                leftPadding: Math.round(18 * root.s)
                rightPadding: Math.round(56 * root.s)
                enabled: !root.busy
                Accessible.name: "Password for " + (root.userRealName || root.userName)
                Accessible.passwordEdit: true
                KeyNavigation.tab: signInButton
                KeyNavigation.backtab: users
                onAccepted: root.signIn()
                Keys.onEscapePressed: text = ""
                onTextChanged: if (root.message !== "") root.message = ""
                background: Rectangle {
                    radius: Math.round(14 * root.s)
                    color: Qt.rgba(11 / 255, 14 / 255, 20 / 255, 0.62)
                    border.width: password.activeFocus ? 2 : 1
                    border.color: root.message !== "" ? root.danger : password.activeFocus ? root.accent2 : root.hairline
                }
                Button {
                    id: reveal
                    checkable: true
                    anchors.right: parent.right
                    anchors.rightMargin: Math.round(8 * root.s)
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.round(40 * root.s); height: width
                    focusPolicy: Qt.TabFocus
                    Accessible.name: checked ? "Hide password" : "Show password"
                    KeyNavigation.tab: signInButton
                    background: Rectangle {
                        radius: width / 2
                        color: reveal.hovered || reveal.activeFocus ? Qt.rgba(1, 1, 1, 0.08) : "transparent"
                        border.width: reveal.activeFocus ? 2 : 0
                        border.color: root.accent2
                    }
                    contentItem: Image {
                        source: reveal.checked ? "assets/eye-off.svg" : "assets/eye.svg"
                        sourceSize: Qt.size(Math.round(20 * root.s), Math.round(20 * root.s))
                        fillMode: Image.Pad
                        opacity: 0.8
                    }
                }
            }

            // Caps Lock and sign-in problems
            Text {
                Layout.fillWidth: true
                visible: text !== ""
                text: root.message !== "" ? root.message : (keyboard.capsLock ? "Caps Lock is on." : "")
                color: root.message !== "" ? root.danger : root.warning
                wrapMode: Text.WordWrap
                font.family: root.fontFamily
                font.pixelSize: Math.round(14 * root.s)
                Accessible.role: Accessible.AlertMessage
                Accessible.name: text
            }

            // Sign in
            Button {
                id: signInButton
                Layout.fillWidth: true
                Layout.preferredHeight: Math.round(52 * root.s)
                enabled: !root.busy && root.userName !== ""
                Accessible.name: "Sign in"
                KeyNavigation.tab: session
                KeyNavigation.backtab: password
                onClicked: root.signIn()
                Keys.onReturnPressed: root.signIn()
                Keys.onEnterPressed: root.signIn()
                background: Rectangle {
                    radius: Math.round(14 * root.s)
                    gradient: Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop { position: 0; color: signInButton.down ? "#6A4BF5" : root.accent }
                        GradientStop { position: 1; color: signInButton.down ? "#0EA5C6" : root.accent2 }
                    }
                    opacity: signInButton.enabled ? 1 : 0.6
                    Rectangle {      // keeps the white label at WCAG AA over the cyan end
                        anchors.fill: parent; radius: parent.radius; color: "#000000"
                        opacity: signInButton.hovered ? 0.10 : 0.18
                    }
                    Rectangle {
                        anchors.fill: parent; anchors.margins: -4; radius: parent.radius + 4
                        color: "transparent"; border.width: 2; border.color: root.accent2
                        visible: signInButton.activeFocus
                    }
                }
                contentItem: Text {
                    text: root.busy ? "Signing in…" : "Sign in"
                    color: "#FFFFFF"
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    font.family: root.fontFamily
                    font.pixelSize: Math.round(17 * root.s)
                    font.weight: Font.DemiBold
                }
            }

            // Session
            RowLayout {
                Layout.fillWidth: true
                spacing: Math.round(10 * root.s)
                Text {
                    text: "Session"
                    color: root.muted
                    font.family: root.fontFamily
                    font.pixelSize: Math.round(14 * root.s)
                }
                ComboBox {
                    id: session
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.round(40 * root.s)
                    model: sessionModel
                    textRole: "name"
                    currentIndex: root.sessionIndex
                    onActivated: index => root.sessionIndex = index
                    Accessible.name: "Session: " + displayText
                    KeyNavigation.tab: users.count > 1 ? users : password
                    KeyNavigation.backtab: signInButton
                    font.family: root.fontFamily
                    font.pixelSize: Math.round(14 * root.s)
                    background: Rectangle {
                        radius: Math.round(10 * root.s)
                        color: session.hovered ? Qt.rgba(1, 1, 1, 0.07) : Qt.rgba(1, 1, 1, 0.04)
                        border.width: session.activeFocus ? 2 : 1
                        border.color: session.activeFocus ? root.accent2 : root.hairline
                    }
                    contentItem: Text {
                        leftPadding: Math.round(12 * root.s)
                        text: session.displayText
                        color: root.text
                        font: session.font
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }
                    indicator: Text {
                        x: session.width - width - Math.round(12 * root.s)
                        anchors.verticalCenter: parent.verticalCenter
                        text: "⌄"
                        color: root.muted
                        font.pixelSize: Math.round(16 * root.s)
                    }
                    delegate: ItemDelegate {
                        required property int index
                        required property string name
                        width: session.width
                        highlighted: session.highlightedIndex === index
                        contentItem: Text {
                            text: name
                            color: root.text
                            font: session.font
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle { color: highlighted ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.35) : "transparent" }
                    }
                    popup: Popup {
                        y: session.height + 4
                        width: session.width
                        padding: 4
                        implicitHeight: contentItem.implicitHeight + 8
                        contentItem: ListView {
                            clip: true
                            implicitHeight: contentHeight
                            model: session.popup.visible ? session.delegateModel : null
                            currentIndex: session.highlightedIndex
                        }
                        background: Rectangle {
                            radius: Math.round(10 * root.s)
                            color: "#1C2333"
                            border.color: root.hairline
                        }
                    }
                }
            }
        }
    }

    // --------------------------------------------------------------------------------------- power, bottom right
    Row {
        anchors { right: parent.right; bottom: parent.bottom; margins: Math.round(40 * root.s) }
        spacing: Math.round(14 * root.s)
        Repeater {
            model: [
                { label: "Sleep", icon: "assets/sleep.svg", can: sddm.canSuspend, act: "suspend" },
                { label: "Restart", icon: "assets/restart.svg", can: sddm.canReboot, act: "reboot" },
                { label: "Shut down", icon: "assets/power.svg", can: sddm.canPowerOff, act: "powerOff" }
            ]
            delegate: Column {
                id: power
                required property var modelData
                spacing: Math.round(8 * root.s)
                visible: modelData.can
                Button {
                    id: pb
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: Math.round(52 * root.s); height: width
                    focusPolicy: Qt.StrongFocus
                    Accessible.name: power.modelData.label
                    onClicked: {
                        if (power.modelData.act === "suspend") sddm.suspend();
                        else if (power.modelData.act === "reboot") sddm.reboot();
                        else sddm.powerOff();
                    }
                    background: Rectangle {
                        radius: width / 2
                        color: pb.hovered ? Qt.rgba(1, 1, 1, 0.14) : root.glass
                        border.width: pb.activeFocus ? 2 : 1
                        border.color: pb.activeFocus ? root.accent2 : root.hairline
                    }
                    contentItem: Image {
                        source: power.modelData.icon
                        sourceSize: Qt.size(Math.round(22 * root.s), Math.round(22 * root.s))
                        fillMode: Image.Pad
                    }
                }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: power.modelData.label
                    color: root.muted
                    font.family: root.fontFamily
                    font.pixelSize: Math.round(12 * root.s)
                }
            }
        }
    }

    // ------------------------------------------------------------------------------------------- machine name
    Text {
        anchors { right: parent.right; top: parent.top; margins: Math.round(36 * root.s) }
        text: sddm.hostName
        color: Qt.rgba(230 / 255, 234 / 255, 242 / 255, 0.55)
        font.family: root.fontFamily
        font.pixelSize: Math.round(14 * root.s)
        font.letterSpacing: 1 * root.s
    }

    Component.onCompleted: {
        readServer();
        password.forceActiveFocus();
    }
}
