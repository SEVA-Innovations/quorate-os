// qmlshot - render a Quorate QML surface offscreen with a mock SDDM context and save a PNG.
// Development tool for previews and checks (not shipped). Uses the same Qt and QML as the target system.
//   QT_QPA_PLATFORM=offscreen qmlshot --qml Main.qml --config theme.conf --size 1920x1080 --out shot.png
//          [--eval "js run in the root object's scope after load"] [--set name=value] [--wait ms]
#include <QCommandLineParser>
#include <QFileInfo>
#include <QGuiApplication>
#include <QQmlContext>
#include <QQmlEngine>
#include <QQmlExpression>
#include <QQmlProperty>
#include <QQmlPropertyMap>
#include <QQuickItem>
#include <QQuickView>
#include <QSettings>
#include <QStandardItemModel>
#include <QTimer>

class MockSddm : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QString hostName MEMBER m_host CONSTANT)
    Q_PROPERTY(bool canPowerOff MEMBER m_true CONSTANT)
    Q_PROPERTY(bool canReboot MEMBER m_true CONSTANT)
    Q_PROPERTY(bool canSuspend MEMBER m_true CONSTANT)
    Q_PROPERTY(bool canHibernate MEMBER m_false CONSTANT)
    Q_PROPERTY(bool canHybridSleep MEMBER m_false CONSTANT)
public:
    explicit MockSddm(const QString &host) : m_host(host) {}
    Q_INVOKABLE void login(const QString &user, const QString &, int) { qInfo("login(%s)", qPrintable(user)); }
    Q_INVOKABLE void powerOff() {}
    Q_INVOKABLE void reboot() {}
    Q_INVOKABLE void suspend() {}
Q_SIGNALS:
    void informationMessage(const QString &message);
    void loginFailed();
    void loginSucceeded();
private:
    QString m_host;
    bool m_true = true, m_false = false;
};

class Keyboard : public QObject
{
    Q_OBJECT
    Q_PROPERTY(bool capsLock MEMBER m_caps CONSTANT)
    Q_PROPERTY(bool numLock MEMBER m_num CONSTANT)
public:
    bool m_caps = false, m_num = false;
};

class SessionModel : public QStandardItemModel
{
    Q_OBJECT
    Q_PROPERTY(int lastIndex MEMBER m_last CONSTANT)
    Q_PROPERTY(int count READ count CONSTANT)
public:
    SessionModel() { appendRow(new QStandardItem(QStringLiteral("Plasma (Wayland)"))); }
    QHash<int, QByteArray> roleNames() const override { return {{Qt::DisplayRole, "name"}}; }
    int count() const { return rowCount(); }
    int m_last = 0;
};

int main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
    QCommandLineParser p;
    QCommandLineOption qml("qml", "QML file", "file"), out("out", "PNG", "file"), size("size", "WxH", "size", "1920x1080"),
        conf("config", "theme.conf", "file"), eval("eval", "JS", "js"), set("set", "name=value", "kv"),
        wait("wait", "ms", "ms", "700"), host("host", "host name", "name", "q-dod-ws01"), caps("caps", "Caps Lock on"),
        secondary("secondary", "not the primary screen");
    p.addOptions({qml, out, size, conf, eval, set, wait, host, caps, secondary});
    p.process(app);

    auto *config = new QQmlPropertyMap(&app);
    if (p.isSet(conf)) {
        QSettings s(p.value(conf), QSettings::IniFormat), u(p.value(conf) + ".user", QSettings::IniFormat);
        for (const QString &k : s.allKeys())
            config->insert(k, s.value(k));
        for (const QString &k : u.allKeys())
            if (!u.value(k).toString().isEmpty())
                config->insert(k, u.value(k));
    }
    MockSddm sddm(p.value(host));
    Keyboard kb;
    kb.m_caps = p.isSet(caps);
    SessionModel sessions;
    QStandardItemModel users;

    QQuickView view;
    view.setResizeMode(QQuickView::SizeRootObjectToView);
    QQmlContext *ctx = view.rootContext();
    ctx->setContextProperty("config", config);
    ctx->setContextProperty("sddm", &sddm);
    ctx->setContextProperty("keyboard", &kb);
    ctx->setContextProperty("sessionModel", &sessions);
    ctx->setContextProperty("userModel", &users);
    ctx->setContextProperty("primaryScreen", !p.isSet(secondary));
    const QStringList wh = p.value(size).split('x');
    view.resize(wh.value(0).toInt(), wh.value(1).toInt());
    view.setSource(QUrl::fromLocalFile(QFileInfo(p.value(qml)).absoluteFilePath()));
    if (view.status() != QQuickView::Ready) {
        for (const auto &e : view.errors())
            qCritical("%s", qPrintable(e.toString()));
        return 1;
    }
    view.show();
    QQuickItem *root = view.rootObject();
    for (const QString &kv : p.values(set)) {
        const int i = kv.indexOf('=');
        QQmlProperty::write(root, kv.left(i), kv.mid(i + 1));
    }
    int rc = 0;
    QTimer::singleShot(200, [&]() {
        for (const QString &js : p.values(eval)) {
            QQmlExpression e(qmlContext(root), root, js);
            e.evaluate();
            if (e.hasError())
                qCritical("eval: %s", qPrintable(e.error().toString()));
        }
    });
    QTimer::singleShot(p.value(wait).toInt(), [&]() {
        rc = view.grabWindow().save(p.value(out)) ? 0 : 2;
        app.quit();
    });
    app.exec();
    return rc;
}

#include "main.moc"
