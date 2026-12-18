import os, tempfile, shutil, sys, subprocess, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
import pytest
from PIL import Image
from PySide6.QtCore import Qt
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


BASE = _test_base('sorttests')
_N = [0]


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


def gio_set(folder, key, value):
    subprocess.run(["gio", "set", "-t", "string", folder, "metadata::" + key, value], check=True)


@pytest.fixture
def folder(qapp):
    """Files whose name, mtime, size and type orders all differ."""
    _N[0] += 1
    d = os.path.join(BASE, "run_%d_%d" % (os.getpid(), _N[0]))
    os.makedirs(d)
    # name: b2.png, c10.jpg, d_small.png, e.webp ... mtime: reversed creation order
    specs = [("e.webp", "WEBP", (40, 40)), ("c10.jpg", "JPEG", (300, 300)),
             ("b2.png", "PNG", (200, 200)), ("d_small.png", "PNG", (8, 8)),
             ("a1.bmp", "BMP", (120, 90))]
    t0 = time.time() - 10000
    for i, (name, fmt, size) in enumerate(specs):
        p = os.path.join(d, name)
        Image.new("RGB", size, (i * 40, 100, 50)).save(p, fmt)
        os.utime(p, (t0 + i * 100, t0 + i * 100))   # e oldest ... a1 newest
    return d


def names(paths):
    return [os.path.basename(p) for p in paths]


def mkwin(path):
    w = cv.Viewer(path)
    w.show_error = lambda m: pytest.fail(m)
    w.resize(800, 600)
    w.show()
    QApplication.processEvents()
    return w


def test_default_is_name(folder):
    assert cv.folder_sort(folder)[0] == "name"
    assert names(cv.list_images(folder)) == ["a1.bmp", "b2.png", "c10.jpg", "d_small.png", "e.webp"]


def test_real_gio_icon_view_mtime_reversed(folder):
    gio_set(folder, "nautilus-icon-view-sort-by", "modification date")
    gio_set(folder, "nautilus-icon-view-sort-reversed", "true")
    assert cv.folder_sort(folder)[:2] == ("mtime", True)
    assert names(cv.list_images(folder)) == ["a1.bmp", "d_small.png", "b2.png", "c10.jpg", "e.webp"]
    gio_set(folder, "nautilus-icon-view-sort-reversed", "false")
    assert names(cv.list_images(folder)) == ["e.webp", "c10.jpg", "b2.png", "d_small.png", "a1.bmp"]


def test_real_gio_size_and_type(folder):
    gio_set(folder, "nautilus-icon-view-sort-by", "size")
    by_size = names(cv.list_images(folder))
    sizes = [os.path.getsize(os.path.join(folder, n)) for n in by_size]
    assert sizes == sorted(sizes), (by_size, sizes)
    gio_set(folder, "nautilus-icon-view-sort-by", "type")
    by_type = names(cv.list_images(folder))
    # descriptions: GIF < JPEG < PNG < WebP < Windows BMP -> here: bmp last ("Windows BMP image")
    assert by_type == ["c10.jpg", "b2.png", "d_small.png", "e.webp", "a1.bmp"], by_type
    gio_set(folder, "nautilus-icon-view-sort-reversed", "true")
    assert names(cv.list_images(folder)) == list(reversed(by_type))


def test_real_gio_list_view_used_when_icon_absent(folder):
    gio_set(folder, "nautilus-list-view-sort-column", "date_modified")
    gio_set(folder, "nautilus-list-view-sort-reversed", "true")
    mode, rev, src = cv.folder_sort(folder)
    assert (mode, rev, src) == ("mtime", True, "nautilus-list-view-sort-column")


def test_folder_metadata_readable(folder):
    gio_set(folder, "nautilus-icon-view-sort-by", "size")
    out = subprocess.run(["gio", "info", "-a", "metadata::*", folder], capture_output=True, text=True).stdout
    assert "nautilus-icon-view-sort-by: size" in out
    assert cv.folder_sort(folder)[0] == "size"


def test_mapping_of_modes(monkeypatch, folder):
    cases = {"name": "name", "size": "size", "type": "type", "modification date": "mtime",
             "date_modified": "mtime", "access date": "atime", "date_accessed": "atime",
             "creation date": "btime", "date_created": "btime", "starred": "name", "trashed": "mtime",
             "weird-future-mode": "name"}
    for raw, want in cases.items():
        monkeypatch.setattr(cv, "_gio_attrs", lambda f, a, raw=raw: {"metadata::nautilus-icon-view-sort-by": raw})
        assert cv.folder_sort(folder)[0] == want, raw


def test_viewer_navigation_follows_folder_sort(folder):
    gio_set(folder, "nautilus-icon-view-sort-by", "modification date")   # oldest first: e, c10, b2, d_small, a1
    w = mkwin(os.path.join(folder, "e.webp"))
    assert names(w.files) == ["e.webp", "c10.jpg", "b2.png", "d_small.png", "a1.bmp"]
    assert w.index == 0
    QTest.keyClick(w, Qt.Key_Right)
    assert os.path.basename(w.current_path()) == "c10.jpg"
    QTest.keyClick(w, Qt.Key_End)
    assert os.path.basename(w.current_path()) == "a1.bmp"
    w.close()


def test_resort_after_save_and_delete(folder):
    gio_set(folder, "nautilus-icon-view-sort-by", "modification date")
    w = mkwin(os.path.join(folder, "e.webp"))   # oldest, first
    # edit and save -> e.webp becomes newest -> moves to the end, still displayed
    QTest.keyClick(w, Qt.Key_H)
    QTest.keyClick(w, Qt.Key_S, Qt.ControlModifier)
    assert not w.dirty
    assert names(w.files) == ["c10.jpg", "b2.png", "d_small.png", "a1.bmp", "e.webp"]
    assert os.path.basename(w.current_path()) == "e.webp" and w.index == 4
    # delete last -> previous in current order shown
    w.confirm_delete = lambda p: True
    QTest.keyClick(w, Qt.Key_Delete)
    assert os.path.basename(w.current_path()) == "a1.bmp"
    # delete middle -> next in current order shown
    QTest.keyClick(w, Qt.Key_Home)
    QTest.keyClick(w, Qt.Key_Right)
    assert os.path.basename(w.current_path()) == "b2.png"
    QTest.keyClick(w, Qt.Key_Delete)
    assert os.path.basename(w.current_path()) == "d_small.png"
    assert names(w.files) == ["c10.jpg", "d_small.png", "a1.bmp"]
    w.close()
    # clean this test's trash entries
    info = os.path.expanduser("~/.local/share/Trash/info")
    for f in os.listdir(info):
        txt = open(os.path.join(info, f)).read()
        if folder in txt:
            n = f[:-len(".trashinfo")]
            os.remove(os.path.join(info, f))
            fp = os.path.expanduser("~/.local/share/Trash/files/" + n)
            if os.path.isdir(fp): shutil.rmtree(fp)
            elif os.path.exists(fp): os.remove(fp)
