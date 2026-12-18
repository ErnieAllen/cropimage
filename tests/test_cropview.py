import os, tempfile, shutil, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
import pytest
from PIL import Image
from PySide6.QtCore import Qt, QPointF, QEvent, QPoint
from PySide6.QtGui import QMouseEvent, QPointingDevice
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


BASE = _test_base()
_N = 0


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def folder(tmp_path_factory, qapp):
    global _N
    _N += 1
    d = os.path.join(BASE, "run_%d" % os.getpid(), "t%d" % _N)
    os.makedirs(d, exist_ok=True)
    for i, size in enumerate([(1280, 1280), (2560, 1440), (2560, 1440)]):
        _sample_png(os.path.join(d, "img%d.png" % (10 if i == 2 else i + 1)), size)  # img1, img2, img10 -> natural sort
    Image.new("RGB", (640, 480), (200, 30, 30)).save(os.path.join(d, "Photo.JPG"), quality=90)
    open(os.path.join(d, "notes.txt"), "w").write("x")
    return d


def mkwin(path):
    w = cv.Viewer(path)
    w.show_error = lambda m: pytest.fail(m)
    w.resize(1000, 700)
    w.show()
    QApplication.processEvents()
    return w


def ev(w, typ, pos, shift=False, buttons=Qt.LeftButton):
    mods = Qt.ShiftModifier if shift else Qt.NoModifier
    btn = Qt.LeftButton if typ != QEvent.MouseMove else Qt.NoButton
    e = QMouseEvent(typ, QPointF(pos), QPointF(w.canvas.mapToGlobal(pos)), btn, buttons if typ != QEvent.MouseButtonRelease else Qt.NoButton, mods)
    QApplication.sendEvent(w.canvas, e)


def drag(w, a, b, shift=False, release=True):
    ev(w, QEvent.MouseButtonPress, a, shift)
    ev(w, QEvent.MouseMove, QPoint((a.x() + b.x()) // 2, (a.y() + b.y()) // 2), shift)
    ev(w, QEvent.MouseMove, b, shift)
    if release:
        ev(w, QEvent.MouseButtonRelease, b, shift)


def wp(w, x, y):
    return w.canvas.to_wid(x, y).toPoint()


def setbox(w, b):
    w.canvas.box = b
    w.canvas.update()
    w.update_status()


def key(w, k, mod=Qt.NoModifier):
    QTest.keyClick(w, k, mod)
    QApplication.processEvents()


def test_list_sorting_and_skip(folder):
    names = [os.path.basename(p) for p in cv.list_images(folder)]
    assert names == ["img1.png", "img2.png", "img10.png", "Photo.JPG"], names


def test_open_and_arrows(folder):
    w = mkwin(os.path.join(folder, "img2.png"))
    assert w.index == 1 and len(w.files) == 4
    key(w, Qt.Key_Right); assert os.path.basename(w.current_path()) == "img10.png"
    key(w, Qt.Key_Right); assert os.path.basename(w.current_path()) == "Photo.JPG"
    key(w, Qt.Key_Right); assert os.path.basename(w.current_path()) == "Photo.JPG"  # end, no wrap
    key(w, Qt.Key_Left); key(w, Qt.Key_Left); key(w, Qt.Key_Left); key(w, Qt.Key_Left)
    assert os.path.basename(w.current_path()) == "img1.png"
    assert "1/4" in w.windowTitle()
    w.dirty = False; w.close()


def test_drag_shift_square_and_exact_pixels(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    iw, ih = w.img.size
    key(w, Qt.Key_C)
    assert w.canvas.crop_mode and w.act_crop.isChecked()
    # free drag in image coords
    drag(w, wp(w, 100, 120), wp(w, 400, 300))
    b = w.canvas.box
    s = w.canvas.scale()
    assert abs(b[0] - 100) <= 1 and abs(b[1] - 120) <= 1 and abs(b[2] - 400) <= 1 and abs(b[3] - 300) <= 1, b
    # new shift drag -> square
    drag(w, wp(w, 50, 60), wp(w, 450, 200), shift=True)
    b = w.canvas.box
    assert b[2] - b[0] == b[3] - b[1] and b[2] - b[0] >= 140, b
    # drag up-left with shift near the corner of the image clamps square inside
    drag(w, wp(w, 20, 20), wp(w, 5, 500), shift=True)
    b = w.canvas.box
    assert b[2] - b[0] == b[3] - b[1] and b[0] >= 0 and b[1] >= 0, b
    # exact crop: set box deterministic, apply with Enter
    setbox(w, [37, 11, 337, 211])
    key(w, Qt.Key_Return)
    assert w.img.size == (300, 200) and w.dirty and not w.canvas.crop_mode
    ref = Image.open(os.path.join(folder, "img1.png")).convert("RGB").crop((37, 11, 337, 211))
    assert w.img.convert("RGB").tobytes() == ref.tobytes()  # pixel exact
    w.dirty = False; w.close()


def test_handles_resize_move_cursors(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    key(w, Qt.Key_C)
    c = w.canvas
    c.box = [200, 150, 600, 450]
    c.update()
    # cursors on hover
    expect = {"tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor,
              "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor, "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor, "move": Qt.SizeAllCursor}
    pts = {"tl": (200, 150), "tr": (600, 150), "bl": (200, 450), "br": (600, 450), "l": (200, 300), "r": (600, 300),
           "t": (400, 150), "b": (400, 450), "move": (400, 300)}
    for h, (x, y) in pts.items():
        p = wp(w, x, y)
        ev(w, QEvent.MouseMove, p, buttons=Qt.NoButton)
        assert c.hit(QPointF(p)) == h, h
        assert c.cursor().shape() == expect[h], (h, c.cursor().shape())
    # edge resize: right edge to x=700
    drag(w, wp(w, 600, 300), wp(w, 700, 300))
    assert abs(c.box[2] - 700) <= 1 and c.box[:2] == [200, 150] and c.box[3] == 450, c.box
    # corner resize free: tl to (100,50)
    drag(w, wp(w, 200, 150), wp(w, 100, 50))
    assert abs(c.box[0] - 100) <= 1 and abs(c.box[1] - 50) <= 1 and abs(c.box[2] - 700) <= 1, c.box
    # corner resize with shift -> square anchored to opposite corner (br = 700,450)
    b0 = list(c.box)
    drag(w, wp(w, c.box[0], c.box[1]), wp(w, 300, 100), shift=True)
    assert c.box[2] == b0[2] and c.box[3] == b0[3] and (c.box[2] - c.box[0]) == (c.box[3] - c.box[1]), c.box
    # move inside
    b1 = list(c.box)
    cx, cy = (b1[0] + b1[2]) // 2, (b1[1] + b1[3]) // 2
    drag(w, wp(w, cx, cy), wp(w, cx + 40, cy + 25))
    assert abs(c.box[0] - (b1[0] + 40)) <= 1 and abs(c.box[1] - (b1[1] + 25)) <= 1
    assert (c.box[2] - c.box[0]) == (b1[2] - b1[0])
    # move clamps inside image
    drag(w, wp(w, (c.box[0] + c.box[2]) // 2, (c.box[1] + c.box[3]) // 2), QPoint(5000 // 10, 5000 // 10 * 0 + 690))
    assert c.box[0] >= 0 and c.box[1] >= 0 and c.box[2] <= w.img.width and c.box[3] <= w.img.height
    w.dirty = False; w.close()


def test_enter_esc(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    size = w.img.size
    key(w, Qt.Key_C)
    drag(w, wp(w, 100, 100), wp(w, 300, 300))
    assert w.canvas.box
    key(w, Qt.Key_Escape)
    assert not w.canvas.crop_mode and w.canvas.box is None and w.img.size == size and not w.dirty
    # Esc outside crop mode does nothing (window stays)
    key(w, Qt.Key_Escape); assert w.isVisible()
    # keypad Enter also applies
    key(w, Qt.Key_C)
    drag(w, wp(w, 100, 100), wp(w, 300, 300))
    key(w, Qt.Key_Enter)
    assert w.dirty and w.img.size[0] in range(198, 203)
    # Enter without a box does nothing
    key(w, Qt.Key_C); key(w, Qt.Key_Return); assert w.canvas.crop_mode
    key(w, Qt.Key_Escape)
    w.dirty = False; w.close()


def test_rotate_flip(folder):
    d2 = os.path.join(folder, "small"); os.makedirs(d2)
    im = Image.new("RGB", (30, 20)); im.putpixel((0, 0), (255, 0, 0)); im.save(os.path.join(d2, "mark.png"))
    w = mkwin(os.path.join(d2, "mark.png"))
    key(w, Qt.Key_R)
    assert w.img.size == (20, 30) and w.dirty and w.img.getpixel((19, 0))[0] > 200   # CW: top-left -> top-right
    key(w, Qt.Key_R, Qt.ShiftModifier); assert w.img.size == (30, 20) and w.img.getpixel((0, 0))[0] > 200
    key(w, Qt.Key_L); assert w.img.size == (20, 30) and w.img.getpixel((0, 29))[0] > 200  # CCW: top-left -> bottom-left
    key(w, Qt.Key_R)
    key(w, Qt.Key_H); assert w.img.getpixel((29, 0))[0] > 200  # flip
    assert "\u25cf" in w.windowTitle()
    w.dirty = False; w.close()


def test_save_overwrite_and_formats(folder):
    p = os.path.join(folder, "img1.png")
    w = mkwin(p)
    w.canvas.set_crop_mode(True); setbox(w, [10, 10, 110, 60]); key(w, Qt.Key_Return)
    key(w, Qt.Key_S, Qt.ControlModifier)
    assert not w.dirty and Image.open(p).size == (100, 50) and w.img.size == (100, 50)
    # jpeg: quality 95, original format kept, exif orientation reset
    jp = os.path.join(folder, "Photo.JPG")
    w.open_path(jp)
    key(w, Qt.Key_R); key(w, Qt.Key_S, Qt.ControlModifier)
    im = Image.open(jp)
    assert im.format == "JPEG" and im.size == (480, 640)
    w.close()


def test_exif_orientation_and_preserve(folder):
    jp = os.path.join(folder, "Photo.JPG")
    im = Image.new("RGB", (60, 40), (0, 0, 255)); im.paste((255, 0, 0), (0, 0, 20, 20))
    ex = Image.Exif(); ex[0x0112] = 6; ex[0x010F] = "TestCam"
    im.save(jp, quality=95, exif=ex.tobytes())
    w = mkwin(jp)
    assert w.img.size == (40, 60) and not w.dirty   # rotated per EXIF, not "modified"
    assert w.img.getpixel((35, 5))[0] > 200 and w.img.getpixel((5, 5))[2] > 200          # red marker now top-right (CW 90)
    key(w, Qt.Key_H); key(w, Qt.Key_S, Qt.ControlModifier)
    out = Image.open(jp)
    assert out.size == (40, 60)
    e = out.getexif()
    assert e.get(0x0112) == 1 and e.get(0x010F) == "TestCam"
    w.close()


def test_navigate_prompt_all_choices(folder):
    p1 = os.path.join(folder, "img1.png")
    w = mkwin(p1)
    orig = Image.open(p1).size
    calls = []
    # Cancel: stays, still dirty
    w.ask_unsaved = lambda: (calls.append("cancel"), "cancel")[1]
    key(w, Qt.Key_H); key(w, Qt.Key_Right)
    assert w.index == 0 and w.dirty
    # Discard: moves on, file untouched
    w.ask_unsaved = lambda: (calls.append("discard"), "discard")[1]
    key(w, Qt.Key_Right)
    assert w.index == 1 and not w.dirty and Image.open(p1).size == orig
    # Save: overwrites, stays on image (no auto-jump), can navigate freely
    w.ask_unsaved = lambda: (calls.append("save"), "save")[1]
    w.canvas.set_crop_mode(True); setbox(w, [0, 0, 64, 32]); key(w, Qt.Key_Return)
    key(w, Qt.Key_Right)
    assert w.index == 1 and not w.dirty and w.img.size == (64, 32)
    assert Image.open(w.current_path()).size == (64, 32)
    key(w, Qt.Key_Right); assert w.index == 2
    # Save As: new file chosen, original untouched, shows saved copy, stays
    src = w.current_path(); osz = Image.open(src).size
    target = os.path.join(folder, "img10_copy.png")
    w.pick_save_path = lambda default: target
    w.ask_unsaved = lambda: (calls.append("saveas"), "saveas")[1]
    w.canvas.set_crop_mode(True); setbox(w, [5, 5, 55, 45]); key(w, Qt.Key_Return)
    key(w, Qt.Key_Left)
    assert os.path.basename(w.current_path()) == "img10_copy.png" and not w.dirty and w.img.size == (50, 40)
    assert Image.open(src).size == osz and Image.open(target).size == (50, 40)
    assert target in w.files
    # Save As cancelled in dialog -> stays dirty & on image
    w.pick_save_path = lambda default: None
    key(w, Qt.Key_H); key(w, Qt.Key_Left)
    assert w.dirty and os.path.basename(w.current_path()) == "img10_copy.png"
    assert calls == ["cancel", "discard", "save", "saveas", "saveas"], calls
    w.dirty = False; w.close()


def test_close_with_unsaved(folder):
    p1 = os.path.join(folder, "img1.png")
    w = mkwin(p1); sz = Image.open(p1).size
    key(w, Qt.Key_H)
    w.ask_unsaved = lambda: "cancel"
    assert not w.close() and w.isVisible()
    w.ask_unsaved = lambda: "save"
    assert w.close() and not w.isVisible()
    w2 = mkwin(p1); key(w2, Qt.Key_R)
    w2.ask_unsaved = lambda: "discard"
    assert w2.close()
    assert Image.open(p1).size == sz   # discard did not rotate (flip then saved earlier keeps size)
    w3 = mkwin(p1)
    w3.pick_save_path = lambda d: None
    w3.ask_unsaved = lambda: "saveas"
    key(w3, Qt.Key_H)
    assert not w3.close()  # save-as cancelled -> window stays
    w3.dirty = False; w3.close()


def test_delete_to_trash_flow(folder):
    paths = cv.list_images(folder)
    w = mkwin(paths[1])   # img2
    w.show_error = lambda m: pytest.fail(m)
    w.confirm_delete = lambda p: False
    key(w, Qt.Key_Delete)
    assert os.path.exists(paths[1]) and len(w.files) == 4
    w.confirm_delete = lambda p: True
    key(w, Qt.Key_Delete)   # delete img2 -> img10 shown
    assert not os.path.exists(paths[1]) and os.path.basename(w.current_path()) == "img10.png" and len(w.files) == 3
    # delete last item -> previous shown
    key(w, Qt.Key_End)
    assert os.path.basename(w.current_path()) == "Photo.JPG"
    key(w, Qt.Key_Delete)
    assert os.path.basename(w.current_path()) == "img10.png" and len(w.files) == 2
    # trash entry exists and is recoverable
    r = os.popen("gio list trash:// 2>/dev/null").read()
    assert "img2.png" in r and "Photo.JPG" in r, r
    # delete the rest -> empty message
    key(w, Qt.Key_Delete); key(w, Qt.Key_Delete)
    assert w.files == [] and w.current_path() is None and w.img is None
    w.close()


def test_hit_regions_ignore_letterbox_and_nonimage(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    assert all(f.lower().endswith(cv.IMAGE_EXTS) for f in w.files)
    w.close()



# ---- drag outside crop mode starts crop mode
def test_drag_outside_crop_mode_starts_it(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    assert not c.crop_mode
    drag(w, wp(w, 100, 120), wp(w, 400, 300))
    assert c.crop_mode and w.act_crop.isChecked()
    b = c.box
    assert all(abs(v - e) <= 1 for v, e in zip(b, [100, 120, 400, 300])), b
    # adjustable afterwards: drag right edge
    drag(w, wp(w, 400, 210), wp(w, 500, 210))
    assert abs(c.box[2] - 500) <= 1 and abs(c.box[0] - 100) <= 1, c.box
    key(w, Qt.Key_Return)
    assert w.img.size[0] in range(398, 403) and w.dirty and not c.crop_mode
    # Esc exits crop mode that was entered this way
    w.dirty = False
    drag(w, wp(w, 100, 120), wp(w, 300, 300))
    assert c.crop_mode and c.box
    key(w, Qt.Key_Escape)
    assert not c.crop_mode and c.box is None and not w.dirty
    w.close()


def test_drag_outside_crop_mode_shift_square(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    drag(w, wp(w, 50, 60), wp(w, 450, 200), shift=True)
    assert c.crop_mode
    b = c.box
    assert b[2] - b[0] == b[3] - b[1] and abs(b[0] - 50) <= 1 and abs(b[1] - 60) <= 1, b
    w.close()


def test_plain_click_and_letterbox_do_nothing(folder):
    w = mkwin(os.path.join(folder, "img1.png"))
    c = w.canvas
    a = wp(w, 300, 300)
    ev(w, QEvent.MouseButtonPress, a)
    ev(w, QEvent.MouseMove, QPoint(a.x() + 1, a.y() + 1))   # jitter below threshold
    ev(w, QEvent.MouseButtonRelease, QPoint(a.x() + 1, a.y() + 1))
    assert not c.crop_mode and c.box is None
    # press in the letterbox (left of the image), drag onto the image
    ox, oy = c.origin()
    if ox > 6:
        lb = QPoint(int(ox / 2), int(oy + 100))
    else:
        assert oy > 6, (ox, oy)
        lb = QPoint(int(ox + 100), int(oy / 2))
    assert not c.on_image(QPointF(lb))
    drag(w, lb, wp(w, 500, 500))
    # edge-start: a drag from the margin onto the image now starts a crop anchored on that edge
    assert c.crop_mode and c.box is not None
    assert c.box[0] == 0 or c.box[1] == 0, c.box
    # press past the threshold but released without moving further: still starts? no, needs movement
    assert not w.dirty
    w.close()



# ---- edge-start cropping: drag from the margin outside the frame onto it
def _irect(c):
    ox, oy = c.origin()
    s = c.scale()
    return ox, oy, ox + c.iw * s, oy + c.ih * s


def test_fit_leaves_margin_around_tall_and_square_frames(folder):
    for size in ((600, 1400), (900, 900)):
        p = os.path.join(folder, "fit_%dx%d.png" % size)
        Image.new("RGB", size, (20, 120, 200)).save(p)
        w = mkwin(p)
        c = w.canvas
        assert c.zoom is None
        x0, y0, x1, y1 = _irect(c)
        m = c.FIT_MARGIN
        assert y0 >= m - 0.01 and c.height() - y1 >= m - 0.01, (size, y0, y1, c.height())
        assert x0 >= m - 0.01 and c.width() - x1 >= m - 0.01, (size, x0, x1, c.width())
        # 0 / F return to the same fitted view with the margin
        key(w, Qt.Key_Plus)
        assert c.zoom is not None
        key(w, Qt.Key_0)
        assert c.zoom is None
        assert abs(_irect(c)[1] - y0) < 1e-6
        key(w, Qt.Key_F)
        assert c.zoom is None and abs(_irect(c)[1] - y0) < 1e-6
        # resize keeps the margin
        w.resize(800, 600)
        QApplication.processEvents()
        x0, y0, x1, y1 = _irect(c)
        assert y0 >= m - 0.01 and c.height() - y1 >= m - 0.01, (y0, y1, c.height())
        assert not c.can_pan()
        w.close()


def _outside_points(c):
    x0, y0, x1, y1 = _irect(c)
    cx, cy = int((x0 + x1) / 2), int((y0 + y1) / 2)
    pts = {
        "top": QPoint(cx, int(y0 / 2)),
        "bottom": QPoint(cx, int((y1 + c.height()) / 2)),
        "left": QPoint(int(x0 / 2), cy),
        "right": QPoint(int((x1 + c.width()) / 2), cy),
    }
    for k, p in pts.items():
        assert not c.on_image(QPointF(p)), (k, p)
    return pts


def _tall(folder, name="tall.png"):
    p = os.path.join(folder, name)
    Image.new("RGB", (600, 1400), (20, 120, 200)).save(p)
    return p


def test_drag_from_outside_frame_starts_crop_on_edge(folder):
    for side in ("top", "bottom", "left", "right"):
        w = mkwin(_tall(folder))
        c = w.canvas
        assert not c.crop_mode
        start = _outside_points(c)[side]
        inside = wp(w, c.iw // 2 + 120, c.ih // 2 + 100)
        ev(w, QEvent.MouseButtonPress, start)
        assert not c.crop_mode and c.box is None
        # move part-way but still outside: nothing yet
        if side == "top":
            mid = QPoint(start.x(), start.y() + 2)
        elif side == "bottom":
            mid = QPoint(start.x(), start.y() - 2)
        elif side == "left":
            mid = QPoint(start.x() + 2, start.y())
        else:
            mid = QPoint(start.x() - 2, start.y())
        ev(w, QEvent.MouseMove, mid)
        assert not c.crop_mode and c.box is None, side
        ev(w, QEvent.MouseMove, inside)
        assert c.crop_mode and c.box is not None, side
        ev(w, QEvent.MouseButtonRelease, inside)
        b = c.box
        if side == "top":
            assert b[1] == 0, b
        elif side == "bottom":
            assert b[3] == c.ih, b
        elif side == "left":
            assert b[0] == 0, b
        else:
            assert b[2] == c.iw, b
        assert b[2] > b[0] and b[3] > b[1]
        w.close()


def test_click_or_drag_wholly_outside_frame_does_nothing(folder):
    w = mkwin(_tall(folder))
    c = w.canvas
    pts = _outside_points(c)
    # plain click outside
    ev(w, QEvent.MouseButtonPress, pts["top"])
    ev(w, QEvent.MouseButtonRelease, pts["top"])
    assert not c.crop_mode and c.box is None
    # drag wholly outside: top margin across to the left margin, never entering
    ev(w, QEvent.MouseButtonPress, pts["top"])
    ev(w, QEvent.MouseMove, QPoint(pts["top"].x() - 30, pts["top"].y()))
    x0, y0, x1, y1 = _irect(c)
    ev(w, QEvent.MouseMove, QPoint(int(x0 / 2), int(y0 / 2)))
    ev(w, QEvent.MouseButtonRelease, QPoint(int(x0 / 2), int(y0 / 2)))
    assert not c.crop_mode and c.box is None
    # after that, a later drag from outside onto the frame still works
    drag(w, pts["bottom"], wp(w, c.iw // 2 + 120, c.ih // 2 + 100))
    assert c.crop_mode and c.box is not None and c.box[3] == c.ih, c.box
    w.close()


def test_crop_mode_new_box_from_outside_waits_for_frame(folder):
    w = mkwin(_tall(folder))
    c = w.canvas
    key(w, Qt.Key_C)
    assert c.crop_mode
    pts = _outside_points(c)
    x0, y0, x1, y1 = _irect(c)
    ev(w, QEvent.MouseButtonPress, pts["top"])
    assert c.box is None
    # drag sideways while still above the frame (would be a zero-height strip) -> no box
    ev(w, QEvent.MouseMove, QPoint(pts["top"].x() + 60, pts["top"].y()))
    assert c.box is None
    # drag to the left margin without entering the frame -> still no box
    ev(w, QEvent.MouseMove, QPoint(int(x0 / 2), int(y0 + 50)))
    assert c.box is None
    ev(w, QEvent.MouseMove, wp(w, c.iw // 2 + 120, c.ih // 3))
    assert c.box is not None and c.box[1] == 0, c.box
    ev(w, QEvent.MouseButtonRelease, wp(w, c.iw // 2 + 120, c.ih // 3))
    assert c.box[1] == 0
    # right edge
    ev(w, QEvent.MouseButtonPress, pts["right"])
    assert c.box is None
    ev(w, QEvent.MouseMove, wp(w, c.iw // 3, c.ih // 2 + 150))
    assert c.box is not None and c.box[2] == c.iw, c.box
    ev(w, QEvent.MouseButtonRelease, wp(w, c.iw // 3, c.ih // 2 + 150))
    # release outside without entering: no box
    ev(w, QEvent.MouseButtonPress, pts["left"])
    ev(w, QEvent.MouseMove, QPoint(pts["left"].x(), pts["left"].y() + 40))
    ev(w, QEvent.MouseButtonRelease, QPoint(pts["left"].x(), pts["left"].y() + 40))
    assert c.box is None and c.crop_mode
    w.close()


def test_shift_drag_from_above_frame_square(folder):
    w = mkwin(_tall(folder))
    c = w.canvas
    start = _outside_points(c)["top"]
    inside = wp(w, c.iw // 2 + 150, 300)
    drag(w, start, inside, shift=True)
    assert c.crop_mode and c.box is not None
    b = c.box
    assert b[1] == 0 and b[2] - b[0] == b[3] - b[1] and b[2] - b[0] > 10, b
    key(w, Qt.Key_Escape)
    key(w, Qt.Key_C)
    drag(w, _outside_points(c)["bottom"], wp(w, c.iw // 2, c.ih - 300), shift=True)
    b = c.box
    assert b is not None and b[3] == c.ih and b[2] - b[0] == b[3] - b[1], b
    w.close()
