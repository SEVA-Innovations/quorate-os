// quorate-marking - the classification banner of Quorate DOD Desktop.
//
// One full-width strip at the top (and, if chosen, the bottom) of every screen, in the Plasma 6 Wayland session:
//  * wlr-layer-shell surface on the overlay layer with an exclusive zone, so maximized and full-screen windows
//    never cover it (LayerShellQt);
//  * kde_lockscreen_overlay_v1, so KWin keeps it visible above the lock screen (the same privileged protocol
//    plasmashell uses; KWin grants it only to executables whose desktop file lists it in X-KDE-Wayland-Interfaces);
//  * a window per QScreen, created and destroyed as monitors come and go;
//  * transparent for input, never takes focus.
// The level comes from /run/quorate/marking.json, written by quorate-dod-desktop-sync from
// /etc/quorate/classification.json; it is re-read when it changes. If it is missing the banner shows CUI.
//
// --render FILE.png [--width N] draws one banner to a PNG with the offscreen platform (build checks and previews).

#include <QColor>
#include <QCommandLineParser>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QFileSystemWatcher>
#include <QGuiApplication>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QPointer>
#include <QQmlComponent>
#include <QQmlContext>
#include <QQmlEngine>
#include <QQuickWindow>
#include <QScreen>
#include <QStandardPaths>
#include <QTimer>

#include <memory>
#include <vector>

#ifdef QUORATE_WAYLAND
#include <LayerShellQt/Window>
#include <QtWaylandClient/QWaylandClientExtension>
#include <qpa/qplatformnativeinterface.h>
#include "qwayland-kde-lockscreen-overlay-v1.h"

class LockscreenOverlay : public QWaylandClientExtensionTemplate<LockscreenOverlay>,
                          public QtWayland::kde_lockscreen_overlay_v1
{
public:
    LockscreenOverlay() : QWaylandClientExtensionTemplate<LockscreenOverlay>(1) { initialize(); }
    ~LockscreenOverlay() override
    {
        if (isActive()) {
            destroy();
        }
    }
    // Must be called after the layer surface exists and before its first buffer is committed.
    bool allowWindow(QWindow *window)
    {
        if (!isActive()) {
            return false;
        }
        auto *native = QGuiApplication::platformNativeInterface();
        auto *surface = static_cast<struct ::wl_surface *>(native->nativeResourceForWindow("surface", window));
        if (!surface) {
            return false;
        }
        allow(surface);
        return true;
    }
};
#endif

static const char *kMarkingFile = "/run/quorate/marking.json";

class Marking : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QString level READ level NOTIFY changed)
    Q_PROPERTY(QString text READ text NOTIFY changed)
    Q_PROPERTY(QString bg READ bg NOTIFY changed)
    Q_PROPERTY(QString fg READ fg NOTIFY changed)
    Q_PROPERTY(bool bottom READ bottom NOTIFY changed)
    Q_PROPERTY(int barHeight READ barHeight CONSTANT)

public:
    explicit Marking(const QString &path, QObject *parent = nullptr) : QObject(parent), m_path(path)
    {
        load();
        // Watch the folder too: the sync writes a new file and renames it into place.
        m_watcher.addPath(QFileInfo(m_path).absolutePath());
        if (QFile::exists(m_path)) {
            m_watcher.addPath(m_path);
        }
        connect(&m_watcher, &QFileSystemWatcher::directoryChanged, this, &Marking::reload);
        connect(&m_watcher, &QFileSystemWatcher::fileChanged, this, &Marking::reload);
    }

    QString level() const { return m_level; }
    QString text() const { return m_text; }
    QString bg() const { return m_bg; }
    QString fg() const { return m_fg; }
    bool bottom() const { return m_bottom; }
    int barHeight() const { return 24; }

Q_SIGNALS:
    void changed();

private Q_SLOTS:
    void reload()
    {
        if (QFile::exists(m_path) && !m_watcher.files().contains(m_path)) {
            m_watcher.addPath(m_path);
        }
        const QString before = m_level + m_text + m_bg + m_fg + QString::number(m_bottom);
        load();
        if (before != m_level + m_text + m_bg + m_fg + QString::number(m_bottom)) {
            Q_EMIT changed();
        }
    }

private:
    void load()
    {
        // Safe default: CUI (over-marking, never under-marking). Colors from src/brand/tokens.json.
        QString level = QStringLiteral("CUI"), text = QStringLiteral("CUI"), bg = QStringLiteral("#502B85"),
                fg = QStringLiteral("#FFFFFF");
        bool bottom = false;
        QFile f(m_path);
        if (f.open(QIODevice::ReadOnly)) {
            const QJsonObject o = QJsonDocument::fromJson(f.read(64 * 1024)).object();
            const QString l = o.value(QStringLiteral("level")).toString();
            if (l == QLatin1String("UNCLASSIFIED")) {
                level = l;
                text = l;
                bg = QStringLiteral("#007A33");
            }
            const QString t = o.value(QStringLiteral("text")).toString().simplified();
            if (!t.isEmpty() && t.size() <= 120 && t.startsWith(level == QLatin1String("CUI") ? QStringLiteral("C")
                                                                                             : QStringLiteral("U"),
                                                                 Qt::CaseInsensitive)) {
                text = t;
            }
            const QColor b(o.value(QStringLiteral("bg")).toString()), c(o.value(QStringLiteral("fg")).toString());
            if (b.isValid() && c.isValid()) {
                bg = b.name().toUpper();
                fg = c.name().toUpper();
            }
            bottom = o.value(QStringLiteral("bottom")).toBool(false);
        }
        m_level = level;
        m_text = text;
        m_bg = bg;
        m_fg = fg;
        m_bottom = bottom;
    }

    QString m_path, m_level, m_text, m_bg, m_fg;
    bool m_bottom = false;
    QFileSystemWatcher m_watcher;
};

class BannerManager : public QObject
{
    Q_OBJECT
public:
    BannerManager(QQmlEngine *engine, Marking *marking) : m_engine(engine), m_marking(marking)
    {
        m_component = std::make_unique<QQmlComponent>(engine, QUrl(QStringLiteral("qrc:/quorate/Banner.qml")));
        if (m_component->isError()) {
            qFatal("quorate-marking: %s", qPrintable(m_component->errorString()));
        }
#ifdef QUORATE_WAYLAND
        m_overlay = std::make_unique<LockscreenOverlay>();
#endif
        connect(qGuiApp, &QGuiApplication::screenAdded, this, [this](QScreen *) { QTimer::singleShot(0, this, &BannerManager::rebuild); });
        connect(qGuiApp, &QGuiApplication::screenRemoved, this, [this](QScreen *) { QTimer::singleShot(0, this, &BannerManager::rebuild); });
        connect(marking, &Marking::changed, this, &BannerManager::rebuild);
        // The lock-screen protocol global is announced asynchronously: build once it is known (or after 2 s).
        QTimer::singleShot(0, this, &BannerManager::rebuild);
#ifdef QUORATE_WAYLAND
        connect(m_overlay.get(), &LockscreenOverlay::activeChanged, this, &BannerManager::rebuild);
#endif
    }

    void rebuild()
    {
        // Close windows of screens that are gone, and edges no longer wanted.
        for (auto it = m_windows.begin(); it != m_windows.end();) {
            QQuickWindow *w = it->window;
            const bool screenGone = !w || !QGuiApplication::screens().contains(it->screen.data());
            const bool edgeGone = it->bottom && !m_marking->bottom();
#ifdef QUORATE_WAYLAND
            // Windows made before KWin announced the lock-screen protocol are made again, once.
            const bool needsOverlay = m_overlay->isActive() && !it->overlayKnown;
#else
            const bool needsOverlay = false;
#endif
            if (screenGone || edgeGone || needsOverlay) {
                qInfo("quorate-marking: closing a %s banner (%s)", it->bottom ? "bottom" : "top",
                      screenGone ? "screen removed" : (edgeGone ? "bottom banner turned off" : "made again for the lock screen"));
                if (w) {
                    w->close();
                    w->deleteLater();
                }
                it = m_windows.erase(it);
            } else {
                ++it;
            }
        }
        const auto screens = QGuiApplication::screens();
        for (QScreen *screen : screens) {
            ensure(screen, false);
            if (m_marking->bottom()) {
                ensure(screen, true);
            }
        }
    }

private:
    struct Entry {
        QPointer<QQuickWindow> window;
        QPointer<QScreen> screen;
        bool bottom;
        bool overlay;       // allowed above the lock screen
        bool overlayKnown;  // the protocol was available when the window was made
    };

    void ensure(QScreen *screen, bool bottom)
    {
        for (const Entry &e : m_windows) {
            if (e.screen == screen && e.bottom == bottom) {
                return;
            }
        }
        QObject *obj = m_component->createWithInitialProperties({{QStringLiteral("edge"), bottom ? QStringLiteral("bottom") : QStringLiteral("top")}},
                                                                m_engine->rootContext());
        auto *window = qobject_cast<QQuickWindow *>(obj);
        if (!window) {
            qWarning("quorate-marking: Banner.qml did not create a window: %s", qPrintable(m_component->errorString()));
            delete obj;
            return;
        }
        window->setScreen(screen);
        window->setFlags(Qt::FramelessWindowHint | Qt::WindowDoesNotAcceptFocus | Qt::WindowTransparentForInput);
        const int h = m_marking->barHeight();
        window->resize(screen->geometry().width(), h);
        bool overlay = false, overlayKnown = false;
#ifdef QUORATE_WAYLAND
        if (auto *ls = LayerShellQt::Window::get(window)) {
            ls->setLayer(LayerShellQt::Window::LayerOverlay);
            ls->setAnchors(LayerShellQt::Window::Anchors(
                (bottom ? LayerShellQt::Window::AnchorBottom : LayerShellQt::Window::AnchorTop)
                | LayerShellQt::Window::AnchorLeft | LayerShellQt::Window::AnchorRight));
            ls->setExclusiveZone(h);
            ls->setKeyboardInteractivity(LayerShellQt::Window::KeyboardInteractivityNone);
            ls->setActivateOnShow(false);
            ls->setScope(QStringLiteral("quorate-marking"));
            ls->setScreen(screen);
            ls->setCloseOnDismissed(false);
        }
        window->show();
        overlayKnown = m_overlay->isActive();
        overlay = m_overlay->allowWindow(window);
        if (!overlay) {
            qInfo("quorate-marking: lock screen overlay not available; the banner shows on the desktop only");
        }
#else
        window->setGeometry(screen->geometry().left(),
                            bottom ? screen->geometry().bottom() - h + 1 : screen->geometry().top(),
                            screen->geometry().width(), h);
        window->show();
#endif
        m_windows.push_back({window, screen, bottom, overlay, overlayKnown});
        qInfo("quorate-marking: %s banner on %s (%dx%d)%s", bottom ? "bottom" : "top", qPrintable(screen->name()),
              screen->geometry().width(), screen->geometry().height(), overlay ? ", above the lock screen" : "");
    }

    QQmlEngine *m_engine;
    Marking *m_marking;
    std::unique_ptr<QQmlComponent> m_component;
    std::vector<Entry> m_windows;
#ifdef QUORATE_WAYLAND
    std::unique_ptr<LockscreenOverlay> m_overlay;
#endif
};

static int renderToFile(QQmlEngine &engine, const QString &out, int width)
{
    QQmlComponent component(&engine, QUrl(QStringLiteral("qrc:/quorate/Banner.qml")));
    QObject *obj = component.create(engine.rootContext());
    auto *window = qobject_cast<QQuickWindow *>(obj);
    if (!window) {
        qCritical("quorate-marking: %s", qPrintable(component.errorString()));
        return 1;
    }
    window->resize(width, 24);
    window->show();
    int rc = 1;
    QTimer::singleShot(400, [&]() {
        rc = window->grabWindow().save(out) ? 0 : 1;
        qApp->quit();
    });
    qApp->exec();
    return rc;
}

int main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("quorate-marking"));
    app.setDesktopFileName(QStringLiteral("org.quorate.marking"));
    app.setQuitOnLastWindowClosed(false);

    QCommandLineParser parser;
    parser.setApplicationDescription(QStringLiteral("Quorate classification banner"));
    parser.addHelpOption();
    QCommandLineOption fileOpt(QStringLiteral("file"), QStringLiteral("Marking JSON (default %1).").arg(QLatin1String(kMarkingFile)),
                               QStringLiteral("path"), QLatin1String(kMarkingFile));
    QCommandLineOption renderOpt(QStringLiteral("render"), QStringLiteral("Draw one banner to a PNG and exit."), QStringLiteral("png"));
    QCommandLineOption widthOpt(QStringLiteral("width"), QStringLiteral("Width for --render."), QStringLiteral("px"), QStringLiteral("1920"));
    parser.addOptions({fileOpt, renderOpt, widthOpt});
    parser.process(app);

    Marking marking(parser.value(fileOpt));
    QQmlEngine engine;
    engine.rootContext()->setContextProperty(QStringLiteral("marking"), &marking);

    if (parser.isSet(renderOpt)) {
        return renderToFile(engine, parser.value(renderOpt), parser.value(widthOpt).toInt());
    }

    // One banner process per session; a second start (autostart fallback) exits quietly.
    const QString runtime = QStandardPaths::writableLocation(QStandardPaths::RuntimeLocation);
    QLockFile lock(QDir(runtime.isEmpty() ? QDir::tempPath() : runtime).filePath(QStringLiteral("quorate-marking.lock")));
    lock.setStaleLockTime(0);
    if (!lock.tryLock(100)) {
        return 0;
    }

    BannerManager manager(&engine, &marking);
    return app.exec();
}

#include "main.moc"
