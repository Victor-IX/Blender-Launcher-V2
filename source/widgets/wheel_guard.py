from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QWidget


class WheelGuard(QObject):
    """Event filter that keeps the mouse wheel from changing a field's value.

    The wheel event is ignored rather than swallowed, so Qt passes it on to the
    field's parents and scrolling over a field scrolls the page around it.
    """

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return super().eventFilter(watched, event)


def disable_wheel_on_fields(root: QWidget) -> WheelGuard:
    """Stop the wheel from changing every combo box and spin box under `root`.

    Only covers fields that exist when this is called.
    """
    guard = WheelGuard(root)
    fields: list[QWidget] = [*root.findChildren(QComboBox), *root.findChildren(QAbstractSpinBox)]
    for field in fields:
        # The default WheelFocus would still let a scroll pass focus to the field.
        field.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        field.installEventFilter(guard)
    return guard
