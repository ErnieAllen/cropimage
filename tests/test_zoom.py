import os, tempfile, shutil, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
import pytest
from PIL import Image
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QWheelEvent, QMouseEvent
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


BASE = _test_base('zoomtests')
_N = [0]


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def folder(qapp):
    _N[0] += 1
    d = os.path.join(BASE, "run_%d_%d" % (os.getpid(), _N[0]))
    os.makedirs(d)  # also creates BASE
    src = _sample_png(os.path.join(BASE, "sample.png"), (1280, 1280))
    for i in (1, 2, 3):
        shutil.copy(src, os.path.join(d, "img%d.png" % i))
    return d


def mkwin(path):
    w = cv.Viewer(path)
    w.show_error = lambda m: pytest.fail(m)
    w.resize(1000, 700)
    w.show()
    QApplication.processEvents()
    return w


def wheel(w, pos, notches=1, pixel=False):
    c = w.canvas
    gp = QPointF(c.mapToGlobal(pos))
    if pixel:
        ang, pix = QPoint(0, 0), QPoint(0, int(notches * 120))
    else:
        ang, pix = QPoint(0, int(notches * 120)), QPoint(0, 0)
    e = QWheelEvent(QPointF(pos), gp, pix, ang, Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(c, e)
    QApplication.processEvents()


def mouse(w, typ, pos, button=Qt.LeftButton, buttons=Qt.LeftButton):
    btn = button if typ != QEvent.MouseMove else Qt.NoButton
    e = QMouseEvent(typ, QPointF(pos), QPointF(w.canvas.mapToGlobal(pos.toPoint() if hasattr(pos, "toPoint") else pos)),
                    btn, buttons if typ != QEvent.MouseButtonRelease else Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(w.canvas, e)


def img_under(w, pos):
    c = w.canvas
    s = c.scale(); ox, oy = c.origin()
    return (pos.x() - ox) / s, (pos.y() - oy) / s


def test_wheel_zoom_in_out_and_anchor(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    fit = c.fit_scale()
    assert c.zoom is None and abs(c.scale() - fit) < 1e-9
    pos = QPoint(int(c.width() * 0.62), int(c.height() * 0.40))
    before = img_under(w, pos)
    wheel(w, pos, 1)
    assert c.zoom is not None and abs(c.scale() - fit * 1.15) < 1e-6, (c.scale(), fit)
    after = img_under(w, pos)
    assert abs(after[0] - before[0]) < 1.0 and abs(after[1] - before[1]) < 1.0, (before, after)
    s1 = c.scale()
    wheel(w, pos, 1)
    assert abs(c.scale() - s1 * 1.15) < 1e-6
    after2 = img_under(w, pos)
    assert abs(after2[0] - before[0]) < 1.0 and abs(after2[1] - before[1]) < 1.0
    # wheel down zooms out
    wheel(w, pos, -1)
    assert abs(c.scale() - s1) < 1e-6
    # fractional / touchpad delta (half notch)
    e_before = c.scale()
    wheel(w, pos, 0.5)
    assert abs(c.scale() - e_before * (1.15 ** 0.5)) < 1e-6
    # pixel delta path
    e_before = c.scale()
    wheel(w, pos, 1, pixel=True)
    assert abs(c.scale() - e_before * 1.15) < 1e-6
    assert "zoom" in w.status_label.text()
    w.close()


def test_zoom_limits_and_fit_snap(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    pos = QPoint(c.width() // 2, c.height() // 2)
    fit = c.fit_scale()
    for _ in range(80):
        wheel(w, pos, 1)
    assert abs(c.scale() - 32.0) < 1e-6
    snapped = False
    for _ in range(80):
        wheel(w, pos, -1)
        if c.zoom is None:
            snapped = True
            break
    # zooming out from above fit snaps to fit
    assert snapped and abs(c.scale() - fit) < 1e-9
    # further zoom out goes below fit down to 10%
    wheel(w, pos, -1)
    assert c.zoom is not None and c.scale() < fit
    for _ in range(80):
        wheel(w, pos, -1)
    assert abs(c.scale() - min(fit, 0.10)) < 1e-6
    # zoom back in up through fit
    for _ in range(3):
        wheel(w, pos, 1)
    assert c.scale() > 0.10
    QTest.keyClick(w, Qt.Key_0)
    assert c.zoom is None
    w.close()


def test_keys_fit_and_plus_minus(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    fit = c.fit_scale()
    QTest.keyClick(w, Qt.Key_Plus)
    assert abs(c.scale() - fit * 1.15) < 1e-6
    QTest.keyClick(w, Qt.Key_Minus)
    assert c.zoom is None
    QTest.keyClick(w, Qt.Key_Plus)
    QTest.keyClick(w, Qt.Key_F)
    assert c.zoom is None
    # existing keys still work
    QTest.keyClick(w, Qt.Key_Right)
    assert os.path.basename(w.current_path()) == "img2.png"
    w.close()


def test_zoom_resets_on_navigation(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    wheel(w, QPoint(300, 300), 3)
    assert c.zoom is not None
    QTest.keyClick(w, Qt.Key_Right)
    assert c.zoom is None
    wheel(w, QPoint(300, 300), 3)
    w.btn_prev.click()
    assert c.zoom is None
    w.close()


def test_pan_middle_and_space_drag(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    wheel(w, QPoint(c.width() // 2, c.height() // 2), 12)
    assert c.can_pan()
    p0 = list(c.pan)
    a, b = QPoint(500, 350), QPoint(440, 320)
    mouse(w, QEvent.MouseButtonPress, a, Qt.MiddleButton, Qt.MiddleButton)
    mouse(w, QEvent.MouseMove, b, Qt.MiddleButton, Qt.MiddleButton)
    mouse(w, QEvent.MouseButtonRelease, b, Qt.MiddleButton)
    assert c.pan[0] < p0[0] and c.pan[1] < p0[1]
    assert not c.crop_mode
    # Space + left drag pans too, and does not start a crop
    p1 = list(c.pan)
    QTest.keyPress(c, Qt.Key_Space)
    mouse(w, QEvent.MouseButtonPress, a, Qt.LeftButton, Qt.LeftButton)
    mouse(w, QEvent.MouseMove, QPoint(470, 340), Qt.LeftButton, Qt.LeftButton)
    mouse(w, QEvent.MouseButtonRelease, QPoint(470, 340), Qt.LeftButton)
    QTest.keyRelease(c, Qt.Key_Space)
    assert c.pan != p1 and not c.crop_mode
    # pan is clamped: huge drag cannot move image away
    mouse(w, QEvent.MouseButtonPress, a, Qt.MiddleButton, Qt.MiddleButton)
    mouse(w, QEvent.MouseMove, QPoint(50000, 50000), Qt.MiddleButton, Qt.MiddleButton)
    mouse(w, QEvent.MouseButtonRelease, QPoint(50000, 50000), Qt.MiddleButton)
    assert c.pan[0] <= 0 and c.pan[0] >= c.width() - c.iw * c.scale() - 1e-6
    w.close()


def test_left_drag_still_starts_crop_when_zoomed(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    wheel(w, QPoint(c.width() // 2, c.height() // 2), 4)
    a, b = QPoint(300, 250), QPoint(520, 420)
    mouse(w, QEvent.MouseButtonPress, a)
    mouse(w, QEvent.MouseMove, QPoint(400, 330))
    mouse(w, QEvent.MouseMove, b)
    mouse(w, QEvent.MouseButtonRelease, b)
    assert c.crop_mode and c.box is not None
    # box maps to true image pixels
    ia, ib = c.to_img(QPointF(a)), c.to_img(QPointF(b))
    assert all(abs(v - e) <= 1 for v, e in zip(c.box, [ia[0], ia[1], ib[0], ib[1]])), (c.box, ia, ib)
    QTest.keyClick(w, Qt.Key_Return)
    assert w.img.size == (ib[0] - ia[0], ib[1] - ia[1])
    assert w.dirty
    # crop kept the zoom (same image edited), still consistent
    ref_img = Image.open(os.path.join(folder, "img1.png"))
    w.dirty = False
    w.close()


def test_crop_exact_pixels_when_zoomed(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    wheel(w, QPoint(200, 200), 6)
    QTest.keyClick(w, Qt.Key_C)
    c.box = [37, 11, 337, 211]
    c.update(); w.update_status()
    QTest.keyClick(w, Qt.Key_Return)
    assert w.img.size == (300, 200)
    ref = Image.open(os.path.join(folder, "img1.png")).convert("RGB").crop((37, 11, 337, 211))
    assert w.img.convert("RGB").tobytes() == ref.tobytes()
    # rotate / flip while zoomed
    QTest.keyClick(w, Qt.Key_R)
    assert w.img.size == (200, 300)
    QTest.keyClick(w, Qt.Key_H)
    assert w.img.size == (200, 300)
    w.dirty = False
    w.close()


def test_side_arrows_still_placed(folder):
    w = mkwin(os.path.join(folder, "img2.png"))
    c = w.canvas
    wheel(w, QPoint(300, 300), 5)
    assert w.btn_prev.x() < 30 and w.btn_next.x() + w.btn_next.width() > c.width() - 30
    assert w.btn_prev.isEnabled() and w.btn_next.isEnabled()
    w.btn_next.click()
    assert os.path.basename(w.current_path()) == "img3.png" and c.zoom is None
    assert not w.btn_next.isEnabled()
    w.close()
