import os, tempfile, shutil, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
import pytest
from PIL import Image
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
import cropview as cv

def _test_base(name=""):
    """Folder for generated test files: CROPIMAGE_TEST_DIR if set, otherwise the standard
    system temp dir (tempfile.gettempdir(), i.e. $TMPDIR or /tmp)."""
    root = os.environ.get("CROPIMAGE_TEST_DIR") or os.path.join(tempfile.gettempdir(), "_cropimage_test")
    return os.path.join(root, name) if name else root


def _sample_png(path, size):
    """Write a synthetic sample image (no personal files needed)."""
    w, h = size
    im = Image.new("RGB", size)
    px = im.load()
    for y in range(0, h, 4):
        for x in range(0, w, 4):
            c = ((x * 255) // w, (y * 255) // h, 128)
            for yy in range(y, min(y + 4, h)):
                for xx in range(x, min(x + 4, w)):
                    px[xx, yy] = c
    im.save(path)
    return path


BASE = _test_base('arrowtests')
_N = [0]


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


def make_folder(n):
    _N[0] += 1
    d = os.path.join(BASE, "run_%d_%d" % (os.getpid(), _N[0]))
    os.makedirs(d)  # also creates BASE
    src = _sample_png(os.path.join(BASE, "sample.png"), (1280, 1280))
    for i in range(1, n + 1):
        shutil.copy(src, os.path.join(d, "img%02d.png" % i))
    return d


def mkwin(path=None):
    w = cv.Viewer(path)
    w.show_error = lambda m: pytest.fail(m)
    w.resize(1000, 700)
    w.show()
    QApplication.processEvents()
    return w


def state(w):
    return w.btn_prev.isEnabled(), w.btn_next.isEnabled()


def cur(w):
    return os.path.basename(w.current_path()) if w.current_path() else None


def test_buttons_exist_style_and_focus(qapp):
    d = make_folder(3)
    w = mkwin(os.path.join(d, "img02.png"))
    for b in (w.btn_prev, w.btn_next):
        assert b.parent() is w.canvas and b.isVisible()
        assert b.focusPolicy() == Qt.NoFocus
    # placed on the left / right edge, vertically centred
    assert w.btn_prev.x() < 30
    assert w.btn_next.x() + w.btn_next.width() > w.canvas.width() - 30
    for b in (w.btn_prev, w.btn_next):
        assert abs((b.y() + b.height() / 2) - w.canvas.height() / 2) <= 1
    assert w.btn_prev.direction == -1 and w.btn_next.direction == 1
    w.close()


def test_enabled_states(qapp):
    d = make_folder(3)
    w = mkwin(os.path.join(d, "img01.png"))
    assert state(w) == (False, True)            # first
    w.btn_next.click(); assert cur(w) == "img02.png"
    assert state(w) == (True, True)             # middle
    w.btn_next.click(); assert cur(w) == "img03.png"
    assert state(w) == (True, False)            # last
    w.btn_prev.click(); assert cur(w) == "img02.png"
    # keyboard arrows still work and update the buttons
    QTest.keyClick(w, Qt.Key_Left); assert cur(w) == "img01.png" and state(w) == (False, True)
    QTest.keyClick(w, Qt.Key_Right); assert cur(w) == "img02.png" and state(w) == (True, True)
    w.close()

    d1 = make_folder(1)
    w = mkwin(os.path.join(d1, "img01.png"))
    assert state(w) == (False, False)           # single image
    w.close()

    w = mkwin(None)
    assert state(w) == (False, False)           # nothing loaded
    w.close()


def test_disabled_button_click_does_nothing(qapp):
    d = make_folder(2)
    w = mkwin(os.path.join(d, "img01.png"))
    w.btn_prev.click()
    QTest.mouseClick(w.btn_prev, Qt.LeftButton)
    assert cur(w) == "img01.png" and not w.canvas.crop_mode
    w.close()


def test_click_on_button_does_not_start_crop(qapp):
    d = make_folder(3)
    w = mkwin(os.path.join(d, "img02.png"))
    b = w.btn_next
    # press, drag and release on the button must not put the canvas in crop mode
    QTest.mousePress(b, Qt.LeftButton, pos=QPoint(10, 10))
    QTest.mouseMove(b, QPoint(30, 40))
    QTest.mouseRelease(b, Qt.LeftButton, pos=QPoint(30, 40))
    assert not w.canvas.crop_mode and w.canvas.box is None
    # disabled button: drag on it is swallowed too
    QTest.keyClick(w, Qt.Key_End)
    assert not w.btn_next.isEnabled()
    QTest.mousePress(w.btn_next, Qt.LeftButton, pos=QPoint(10, 10))
    QTest.mouseMove(w.btn_next, QPoint(30, 40))
    QTest.mouseRelease(w.btn_next, Qt.LeftButton, pos=QPoint(30, 40))
    assert not w.canvas.crop_mode and cur(w) == "img03.png"
    w.close()


def test_crop_mode_disables_arrows(qapp):
    d = make_folder(3)
    w = mkwin(os.path.join(d, "img02.png"))
    assert state(w) == (True, True)
    QTest.keyClick(w, Qt.Key_C)
    assert w.canvas.crop_mode and state(w) == (False, False)
    QTest.keyClick(w, Qt.Key_Escape)
    assert not w.canvas.crop_mode and state(w) == (True, True)
    w.close()


def test_click_asks_unsaved_prompt(qapp):
    d = make_folder(3)
    w = mkwin(os.path.join(d, "img02.png"))
    calls = []
    QTest.keyClick(w, Qt.Key_H)                  # unsaved edit
    w.ask_unsaved = lambda: (calls.append("cancel"), "cancel")[1]
    w.btn_next.click()
    assert cur(w) == "img02.png" and w.dirty     # cancelled: stays
    w.ask_unsaved = lambda: (calls.append("discard"), "discard")[1]
    w.btn_prev.click()
    assert cur(w) == "img01.png" and not w.dirty
    assert calls == ["cancel", "discard"]
    assert state(w) == (False, True)
    w.close()


def test_state_after_delete(qapp):
    d = make_folder(3)
    w = mkwin(os.path.join(d, "img03.png"))
    assert state(w) == (True, False)
    w.confirm_delete = lambda p: True
    QTest.keyClick(w, Qt.Key_Delete)             # now img02 is last of 2
    assert cur(w) == "img02.png" and state(w) == (True, False)
    QTest.keyClick(w, Qt.Key_Delete)             # only img01 left
    assert cur(w) == "img01.png" and state(w) == (False, False)
    QTest.keyClick(w, Qt.Key_Delete)             # empty folder
    assert w.current_path() is None and state(w) == (False, False)
    w.close()
    info = os.path.expanduser("~/.local/share/Trash/info")
    for f in os.listdir(info):
        if d in open(os.path.join(info, f)).read():
            n = f[:-len(".trashinfo")]
            os.remove(os.path.join(info, f))
            fp = os.path.expanduser("~/.local/share/Trash/files/" + n)
            if os.path.exists(fp): os.remove(fp)


def test_state_after_open_other_folder(qapp):
    d = make_folder(3)
    d1 = make_folder(1)
    w = mkwin(os.path.join(d, "img02.png"))
    assert state(w) == (True, True)
    w.open_path(os.path.join(d1, "img01.png"))
    assert state(w) == (False, False)
    w.open_path(os.path.join(d, "img03.png"))
    assert state(w) == (True, False)
    w.close()
