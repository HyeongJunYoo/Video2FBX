"""Explicitly accept the new source-range screen in existing workflow checks."""
import time
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


def accept_source_range(window, seconds=45):
    deadline = time.monotonic() + seconds
    while window.process is not None:
        QApplication.processEvents()
        QTest.qWait(20)
        if time.monotonic() > deadline:
            raise TimeoutError('Source indexing timed out')
    assert window.pages.currentWidget() is window.range_page, window.result_text.text()
    assert window.range_confirm.isEnabled()
    window._confirm_source_range()


def accept_person_selection(window, index=0, seconds=45):
    deadline = time.monotonic() + seconds
    while window.process is not None or window.stopper is not None:
        QApplication.processEvents()
        QTest.qWait(20)
        if time.monotonic() > deadline:
            raise TimeoutError('Person candidate detection timed out')
    assert window.pages.currentWidget() is window.person_page, window.result_text.text()
    assert window.person_canvas.current == -1 and not window.person_start.isEnabled()
    QTest.keyClicks(window.person_canvas, str(index + 1))
    assert window.person_start.isEnabled()
    window._confirm_person()
