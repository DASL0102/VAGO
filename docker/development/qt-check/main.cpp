#include <QGuiApplication>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QDebug>
#include <memory>

int main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
    QQmlEngine engine;
    QQmlComponent component(&engine);
    component.setData(R"(
        import QtQuick
        import QtQuick.Controls
        import QtQuick.Layouts
        import QtQuick.Shapes
        import QtMultimedia
        Item {
            width: 100
            height: 100
            RowLayout {
                Button { text: "VAGO" }
                Shape {
                    ShapePath { PathLine { x: 16; y: 16 } }
                }
            }
        }
    )", QUrl());
    std::unique_ptr<QObject> root(component.create());
    if (!root) {
        qCritical().noquote() << component.errorString();
        return 1;
    }
    qInfo() << "Qt" << qVersion() << "Quick / QML / Multimedia OK";
}
