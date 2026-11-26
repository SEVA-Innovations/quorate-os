// Quorate Field - SDDM sign-in for Quorate DOD Desktop (SDDM 0.21, Qt 6).
//
// 1. The system-use notice (/etc/quorate/notice.txt via theme.conf.user) must be acknowledged with an explicit
//    action before the sign-in form appears (DoD STIG SRG-OS-000023/24; NIST SP 800-171 3.1.9).
// 2. The classification banner is drawn at the top (and bottom, if chosen) of every screen.
// 3. No user list, no power buttons by default (RHEL 9 STIG GUI rules), user name typed by hand.
// 4. After two idle minutes on the form, the notice comes back for the next person.
// Only QtQuick and QtQuick.Controls.Basic are used, so the greeter needs no Plasma libraries.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: root
    width: 1920
    height: 1080
    color: c.bg

    // --- theme configuration (theme.conf, overridden by the generated theme.conf.user) --------------------------
    function cfg(key, fallback) {
        var v = config[key];
        if (v === undefined || v === null || v === "")
            return fallback;
        if (Array.isArray(v))
            return v.join(", ");
        return String(v);
    }
    function cfgBool(key, fallback) {
        var v = cfg(key, fallback ? "true" : "false");
        return v.toLowerCase() === "true";
    }

    readonly property string markingText: cfg("markingText", "CUI")
    readonly property color markingBg: cfg("markingBg", "#502B85")
    readonly property color markingFg: cfg("markingFg", "#FFFFFF")
    readonly property bool markingBottom: cfgBool("markingBottom", false)
    readonly property string smartcard: cfg("smartcard", "off")
    readonly property int idleSeconds: parseInt(cfg("idleSeconds", "120"))
    readonly property bool isPrimary: typeof primaryScreen === "undefined" ? true : primaryScreen

    // Quorate Field (dod-dark) tokens from src/brand/tokens.json
    QtObject {
        id: c
        readonly property color bg: "#0E1113"
        readonly property color surface: "#161A1D"
        readonly property color surface2: "#1E2327"
        readonly property color border: "#2C3338"
        readonly property color text: "#E8EAEC"
        readonly property color muted: "#8F969C"
        readonly property color accent: "#5B8DEF"
        readonly property color accentStrong: "#2F6BD8"
        readonly property color olive: "#A3A86B"
        readonly property color danger: "#E06C68"
        readonly property color warning: "#D9A441"
        readonly property string ui: "Noto Sans"
        readonly property string mono: "JetBrains Mono"
    }

    property string phase: "notice"         // "notice" -> "login"

    // The notice scrolls with the arrow and page keys while the consent button has the focus.
    function scrollNotice(dy) {
        noticeFlick.contentY = Math.max(0, Math.min(noticeFlick.contentHeight - noticeFlick.height, noticeFlick.contentY + dy));
    }
    Keys.onUpPressed: function(event) { if (phase === "notice") scrollNotice(-40); else event.accepted = false; }
    Keys.onDownPressed: function(event) { if (phase === "notice") scrollNotice(40); else event.accepted = false; }
    Keys.onPressed: function(event) {
        if (phase !== "notice")
            return;
        if (event.key === Qt.Key_PageDown) { scrollNotice(noticeFlick.height - 40); event.accepted = true; }
        else if (event.key === Qt.Key_PageUp) { scrollNotice(-(noticeFlick.height - 40)); event.accepted = true; }
    }
    property string errorText: ""
    property string infoText: ""

    function acknowledge() {
        phase = "login";
        errorText = "";
        idle.restart();
        userField.forceActiveFocus();
    }
    function backToNotice() {
        phase = "notice";
        userField.text = "";
        secretField.text = "";
        errorText = "";
        infoText = "";
        consentButton.forceActiveFocus();
    }
    function signIn() {
        if (userField.text.trim() === "") {
            errorText = "Type your user name.";
            userField.forceActiveFocus();
            return;
        }
        errorText = "";
        infoText = smartcard === "off" ? "Signing in…" : "Checking your password or card…";
        busy = true;
        sddm.login(userField.text.trim(), secretField.text, sessionIndex);
    }
    property bool busy: false
    property int sessionIndex: sessionModel && sessionModel.lastIndex >= 0 ? sessionModel.lastIndex : 0

    Connections {
        target: sddm
        function onLoginFailed() {
            root.busy = false;
            root.infoText = "";
            secretField.text = "";
            root.errorText = root.smartcard === "required"
                ? "Sign-in failed. Check that your card is inserted and your PIN is right."
                : "Sign-in failed. Check your user name and your password or card PIN.";
            secretField.forceActiveFocus();
            idle.restart();
        }
        function onLoginSucceeded() {
            root.busy = false;
            root.infoText = "Starting your session…";
        }
        function onInformationMessage(message) {
            root.infoText = message;
        }
    }

    Timer {
        id: idle
        interval: Math.max(30, root.idleSeconds) * 1000
        running: root.phase === "login" && !root.busy
        onTriggered: root.backToNotice()
    }

    // --- background ------------------------------------------------------------------------------------------
    Image {
        anchors.fill: parent
        source: root.cfg("background", "")
        fillMode: Image.PreserveAspectCrop
        asynchronous: false
        smooth: true
    }
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0.0; color: Qt.rgba(0.055, 0.067, 0.075, 0.55) }
            GradientStop { position: 1.0; color: Qt.rgba(0.055, 0.067, 0.075, 0.80) }
        }
    }

    // --- classification banners --------------------------------------------------------------------------------
    component MarkingBar: Rectangle {
        width: root.width
        height: 24
        color: root.markingBg
        Text {
            anchors.centerIn: parent
            text: root.markingText
            color: root.markingFg
            font.family: c.ui
            font.pixelSize: 13
            font.weight: Font.Bold
            font.letterSpacing: 1.6
            textFormat: Text.PlainText
        }
        Accessible.role: Accessible.StaticText
        Accessible.name: "Classification " + root.markingText
    }
    MarkingBar { id: topBar; anchors.top: parent.top }
    MarkingBar { id: bottomBar; anchors.bottom: parent.bottom; visible: root.markingBottom }

    // --- header: system name and clocks ------------------------------------------------------------------------
    RowLayout {
        id: header
        anchors { top: topBar.bottom; left: parent.left; right: parent.right; margins: 28; topMargin: 22 }
        spacing: 14
        Image {
            source: "assets/quorate-mark-dod.svg"
            sourceSize: Qt.size(34, 34)
            Layout.preferredWidth: 34
            Layout.preferredHeight: 34
        }
        ColumnLayout {
            spacing: 1
            Text { text: root.cfg("edition", "Quorate DOD Desktop"); color: c.text; font.family: c.ui; font.pixelSize: 17; font.weight: Font.DemiBold }
            Text { text: sddm.hostName; color: c.muted; font.family: c.mono; font.pixelSize: 13 }
        }
        Item { Layout.fillWidth: true }
        ColumnLayout {
            spacing: 1
            Text {
                id: localClock
                Layout.alignment: Qt.AlignRight
                color: c.text; font.family: c.mono; font.pixelSize: 17; font.weight: Font.Medium
            }
            Text {
                id: utcClock
                Layout.alignment: Qt.AlignRight
                color: c.muted; font.family: c.mono; font.pixelSize: 13
            }
        }
    }
    Timer {
        interval: 1000; running: true; repeat: true; triggeredOnStart: true
        onTriggered: {
            var now = new Date();
            localClock.text = Qt.formatDateTime(now, "ddd yyyy-MM-dd  HH:mm");
            var u = new Date(now.getTime() + now.getTimezoneOffset() * 60000);
            utcClock.text = Qt.formatDateTime(u, "HH:mm") + " UTC";
        }
    }

    // --- the card ----------------------------------------------------------------------------------------------
    Rectangle {
        id: card
        visible: root.isPrimary
        width: Math.min(720, root.width - 64)
        height: root.phase === "notice" ? noticeCol.implicitHeight + 56 : loginCol.implicitHeight + 56
        anchors.centerIn: parent
        anchors.verticalCenterOffset: 6
        color: c.surface
        radius: 10
        border.color: c.border
        border.width: 1

        // accent rule along the top edge of the card
        Rectangle { x: 1; y: 1; width: parent.width - 2; height: 3; radius: 2; color: root.phase === "notice" ? root.markingBg : c.accent }

        // NOTICE ------------------------------------------------------------------------------------------------
        ColumnLayout {
            id: noticeCol
            visible: root.phase === "notice"
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 28 }
            spacing: 14

            Text {
                text: root.cfg("noticeTitle", "System use notice").toUpperCase()
                color: c.muted; font.family: c.ui; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 1.2
                Layout.fillWidth: true; elide: Text.ElideRight
            }
            Text {
                text: root.cfg("noticeHeading", "Authorized use only")
                color: c.text; font.family: c.ui; font.pixelSize: 24; font.weight: Font.DemiBold
                Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(noticeText.implicitHeight + 32, root.height * 0.46)
                color: c.bg
                radius: 6
                border.color: c.border
                Flickable {
                    id: noticeFlick
                    anchors.fill: parent
                    anchors.margins: 16
                    clip: true
                    contentHeight: noticeText.implicitHeight
                    boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: ScrollBar { policy: noticeFlick.contentHeight > noticeFlick.height ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded }
                    Text {
                        id: noticeText
                        width: noticeFlick.width - 12
                        text: root.cfg("noticeText", "This system is for authorized use only. Activity on this system is monitored and recorded. By signing in you consent to these conditions.")
                        color: c.text; font.family: c.ui; font.pixelSize: 14; lineHeight: 1.22
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 16
                Text {
                    text: "Read the notice. Continuing means you consent to these conditions."
                    color: c.muted; font.family: c.ui; font.pixelSize: 13
                    wrapMode: Text.WordWrap; Layout.fillWidth: true
                }
                QButton {
                    id: consentButton
                    text: "I understand and consent"
                    primary: true
                    focus: root.phase === "notice"
                    onClicked: root.acknowledge()
                }
            }
        }

        // SIGN IN -----------------------------------------------------------------------------------------------
        ColumnLayout {
            id: loginCol
            visible: root.phase === "login"
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 28 }
            spacing: 12

            Text { text: "SIGN IN"; color: c.muted; font.family: c.ui; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 1.2 }
            Text {
                text: "Sign in to " + sddm.hostName
                color: c.text; font.family: c.ui; font.pixelSize: 24; font.weight: Font.DemiBold
                Layout.fillWidth: true; elide: Text.ElideRight
            }
            Rectangle {
                visible: root.smartcard !== "off"
                Layout.fillWidth: true
                Layout.preferredHeight: scText.implicitHeight + 20
                color: Qt.rgba(0.357, 0.553, 0.937, 0.10)
                border.color: Qt.rgba(0.357, 0.553, 0.937, 0.45)
                radius: 6
                Text {
                    id: scText
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                    text: root.smartcard === "required"
                        ? "Smart card required: insert your CAC or PIV card, type your user name, then your card PIN."
                        : "Smart card: insert your CAC or PIV card and type your PIN instead of your password."
                    color: c.text; font.family: c.ui; font.pixelSize: 13; wrapMode: Text.WordWrap
                }
            }
            Text { text: "User name"; color: c.text; font.family: c.ui; font.pixelSize: 13; font.weight: Font.Medium; Layout.topMargin: 4 }
            QField {
                id: userField
                Layout.fillWidth: true
                placeholderText: "user name"
                inputMethodHints: Qt.ImhNoAutoUppercase | Qt.ImhNoPredictiveText | Qt.ImhPreferLowercase
                KeyNavigation.tab: secretField
                onAccepted: secretField.forceActiveFocus()
                onTextChanged: idle.restart()
            }
            Text {
                text: root.smartcard === "required" ? "Card PIN" : (root.smartcard === "off" ? "Password" : "Password or card PIN")
                color: c.text; font.family: c.ui; font.pixelSize: 13; font.weight: Font.Medium; Layout.topMargin: 2
            }
            QField {
                id: secretField
                Layout.fillWidth: true
                echoMode: TextInput.Password
                placeholderText: root.smartcard === "required" ? "PIN" : "••••••••"
                KeyNavigation.tab: signInButton
                onAccepted: root.signIn()
                onTextChanged: idle.restart()
            }
            Text {
                visible: typeof keyboard !== "undefined" && keyboard && keyboard.capsLock
                text: "Caps Lock is on."
                color: c.warning; font.family: c.ui; font.pixelSize: 13
            }
            Text {
                visible: root.errorText !== ""
                text: root.errorText
                color: c.danger; font.family: c.ui; font.pixelSize: 13; wrapMode: Text.WordWrap; Layout.fillWidth: true
                Accessible.role: Accessible.AlertMessage
            }
            Text {
                visible: root.infoText !== "" && root.errorText === ""
                text: root.infoText
                color: c.muted; font.family: c.ui; font.pixelSize: 13; wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.topMargin: 6
                spacing: 12
                QButton {
                    text: "Show the notice"
                    onClicked: root.backToNotice()
                }
                Item { Layout.fillWidth: true }
                ComboBox {
                    id: sessionBox
                    visible: sessionModel && sessionModel.rowCount() > 1
                    model: sessionModel
                    textRole: "name"
                    currentIndex: root.sessionIndex
                    onActivated: function(i) { root.sessionIndex = i }
                    Layout.preferredWidth: 220
                }
                QButton {
                    id: signInButton
                    text: root.busy ? "Signing in…" : "Sign in"
                    primary: true
                    enabled: !root.busy
                    onClicked: root.signIn()
                }
            }
        }
    }

    // --- footer ------------------------------------------------------------------------------------------------
    RowLayout {
        anchors { left: parent.left; right: parent.right; bottom: root.markingBottom ? bottomBar.top : parent.bottom; margins: 24 }
        spacing: 12
        Text {
            text: root.phase === "notice" ? "Scroll with the arrow keys. Press Enter to consent." : "Your session locks after 15 minutes without input."
            color: c.muted; font.family: c.ui; font.pixelSize: 12
        }
        Item { Layout.fillWidth: true }
        QButton {
            visible: root.cfgBool("showPower", false) && sddm.canReboot
            text: "Restart"
            onClicked: sddm.reboot()
        }
        QButton {
            visible: root.cfgBool("showPower", false) && sddm.canPowerOff
            text: "Shut down"
            onClicked: sddm.powerOff()
        }
    }

    Component.onCompleted: {
        if (root.isPrimary)
            consentButton.forceActiveFocus();
    }
}
