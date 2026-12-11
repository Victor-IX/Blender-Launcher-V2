from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QScrollArea, QSpinBox, QVBoxLayout, QWidget

from source.widgets.wheel_guard import disable_wheel_on_fields


def _wheel_event(widget: QWidget) -> QWheelEvent:
    pos = QPointF(widget.rect().center())
    return QWheelEvent(
        pos,
        QPointF(widget.mapToGlobal(pos.toPoint())),
        QPoint(0, 0),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )


def _scroll_down(widget: QWidget):
    QApplication.sendEvent(widget, _wheel_event(widget))


def _page():
    page = QWidget()
    layout = QVBoxLayout(page)
    combo = QComboBox()
    combo.addItems(["a", "b", "c"])
    spin = QSpinBox()
    spin.setValue(5)
    double_spin = QDoubleSpinBox()
    double_spin.setValue(1.5)
    for w in (combo, spin, double_spin):
        layout.addWidget(w)
    layout.addSpacing(2000)

    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(page)
    area.resize(200, 200)
    area.show()
    return area, combo, spin, double_spin


def test_wheel_changes_fields_without_guard(qapplication: QApplication):
    area, combo, spin, _ = _page()
    _scroll_down(combo)
    _scroll_down(spin)
    assert combo.currentIndex() == 1
    assert spin.value() == 4
    area.close()


def test_wheel_over_guarded_fields_leaves_them_unchanged(qapplication: QApplication):
    area, combo, spin, double_spin = _page()
    disable_wheel_on_fields(area)

    for w in (combo, spin, double_spin):
        _scroll_down(w)

    assert combo.currentIndex() == 0
    assert spin.value() == 5
    assert double_spin.value() == 1.5
    assert combo.focusPolicy() == Qt.FocusPolicy.StrongFocus
    area.close()


def test_guard_ignores_the_wheel_event_so_the_page_can_scroll(qapplication: QApplication):
    # A real wheel event that is filtered out but left ignored goes on to the
    # field's parents, which is how the scroll area still scrolls. Synthetic
    # events are never propagated, so check the two halves directly.
    area, combo, _, _ = _page()
    guard = disable_wheel_on_fields(area)
    event = _wheel_event(combo)

    assert guard.eventFilter(combo, event) is True
    assert not event.isAccepted()
    area.close()
