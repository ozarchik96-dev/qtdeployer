#include <limits> // Qt 5.15.2 headers use std::numeric_limits.

#include <QApplication>
#include <QBuffer>
#include <QDebug>
#include <QDirIterator>
#include <QImage>
#include <QLibraryInfo>
#include <QPluginLoader>
#include <QTranslator>
#ifdef QT_SERIALBUS_LIB
#include <QCanBus>
#include <QJsonObject>
#include <QLibrary>
#endif

#include "IVeryslotPlugin.h"
#include "pluginloader.h"
#include "verycore.h"

namespace {

bool checkPlatform(const QDir &qtPlugins)
{
    const QString bundle = QDir(QApplication::applicationDirPath()).canonicalPath();
    for (const QString &path : QApplication::libraryPaths()) {
        const QString dir = QDir(path).canonicalPath();
        if (dir != bundle && !dir.startsWith(bundle + '/')) {
            qCritical() << "Qt plugin search path outside the package:" << path;
            return false;
        }
    }

#ifdef Q_OS_WIN
    const QString platform = "windows";
    const QString file = qtPlugins.filePath("platforms/qwindows.dll");
#else
    const QString platform = "xcb";
    const QString file = qtPlugins.filePath("platforms/libqxcb.so");
#endif
    // Inspect the plugin already loaded by QApplication, without loading it ourselves.
    if (QApplication::platformName() != platform || !QPluginLoader(file).isLoaded()) {
        qCritical() << "Expected Qt platform plugin" << file << "but active platform is"
                    << QApplication::platformName();
        return false;
    }
    return true;
}

bool checkImages()
{
    const QImage image = QImage::fromData(
        QByteArrayLiteral("<svg xmlns='http://www.w3.org/2000/svg' width='1' height='1'>"
                          "<rect width='1' height='1'/></svg>"), "svg");
    if (image.isNull()) {
        qCritical() << "Qt cannot decode SVG images";
        return false;
    }
    for (const char *format : {"png", "jpeg"}) {
        QBuffer buffer;
        buffer.open(QIODevice::WriteOnly);
        if (!image.save(&buffer, format) || QImage::fromData(buffer.data(), format).isNull()) {
            qCritical() << "Qt cannot encode and decode" << format << "images";
            return false;
        }
    }
    return true;
}

bool checkTranslations()
{
    const QString app = Verycore::getPluginsDirPath() + "/app/";
    QStringList required {app + "app_en.qm", app + "app_ru.qm"};
    QDirIterator files(Verycore::getApplicationDirPath(), {"*.qm"}, QDir::Files, QDirIterator::Subdirectories);
    QTranslator translator;
    while (files.hasNext()) {
        const QString file = files.next();
        if (!translator.load(file) || translator.filePath() != file) {
            qCritical() << "Cannot read Qt translation:" << file;
            return false;
        }
        required.removeOne(file);
    }
    if (!required.isEmpty()) {
        qCritical() << "Missing application translations:" << required;
        return false;
    }
    return true;
}

#ifdef QT_SERIALBUS_LIB
bool checkCanBus(const QDir &qtPlugins)
{
    QStringList keys = QCanBus::instance()->plugins();
    const QString directory = qtPlugins.filePath("canbus");
    if (keys.isEmpty()) {
        qCritical() << "Qt found no CAN bus backends in" << directory;
        return false;
    }
    QDirIterator files(directory, QDir::Files);
    while (files.hasNext()) {
        const QString file = files.next();
        if (!QLibrary::isLibrary(file))
            continue;
        QPluginLoader backend(file);
        const QString key = backend.metaData().value("MetaData").toObject().value("Key").toString();
        if (key.isEmpty() || !keys.removeOne(key)) {
            qCritical() << "Qt did not discover a unique CAN bus backend for" << file << key;
            return false;
        }
        if (!backend.load()) {
            qCritical() << "Cannot load CAN bus backend" << file << backend.errorString();
            return false;
        }
    }
    if (!keys.isEmpty()) {
        qCritical() << "CAN bus backends not provided by" << directory << keys;
        return false;
    }
    return true;
}
#endif

bool checkPlugins(QStringList expected)
{
    SensorManager sensors;
    PluginRepositoryModel repository(&sensors);
    PluginLoader loader(&repository, APP_VERSION);
    loader.loadPlugins();
    for (const IVeryslotPlugin *plugin : repository.getPlugins()) {
        const QString name = QDir(plugin->getPluginDirectory()).dirName();
        if (!expected.removeOne(name)) {
            qCritical() << "Loaded an unexpected or duplicate VerySlot2 plugin:" << name;
            return false;
        }
    }
    if (!expected.isEmpty()) {
        qCritical() << "Failed to load VerySlot2 plugins:" << expected;
        return false;
    }
    return true;
}

} // namespace

int main(int argc, char *argv[])
{
    QApplication app(argc, argv);
    Verycore::genertePluginDirPath();
    const QDir qtPlugins(QLibraryInfo::location(QLibraryInfo::PluginsPath));
    if (!checkPlatform(qtPlugins) || !checkImages() || !checkTranslations())
        return 1;
#ifdef QT_SERIALBUS_LIB
    if (!checkCanBus(qtPlugins))
        return 1;
#endif
    return checkPlugins(app.arguments().mid(1)) ? 0 : 1;
}
