#!/usr/bin/env python3
"""Crop View - a minimal image viewer/cropper. See README.txt for keys."""
import ctypes
import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageOps
from PySide6.QtCore import Qt, QRectF, QPointF, QSize, QUrl
from PySide6.QtGui import (QAction, QColor, QPainterPath, QGuiApplication, QIcon, QImage,
                           QKeySequence, QPainter, QPalette, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QFileDialog, QLabel, QMainWindow,
                               QMessageBox, QStatusBar, QToolBar, QToolButton, QWidget)

APP_NAME = "Crop View"
EXT_FORMAT = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP",
              ".bmp": "BMP", ".tif": "TIFF", ".tiff": "TIFF", ".gif": "GIF"}
IMAGE_EXTS = tuple(EXT_FORMAT)
HANDLE_CURSORS = {"tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor,
                  "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor,
                  "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor,
                  "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
                  "move": Qt.SizeAllCursor}


# ---------------------------------------------------------------- helpers
def natural_key(name):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name.casefold())]


# ------------------------------------------------------- Files (Nautilus) sort
# Nautilus 42 stores a folder's sort in GVFS metadata. Icon view (the default
# viewer here) uses "name", "size", "type", "modification date", "access date",
# "creation date"; list view uses column attributes such as "date_modified".
ICON_SORT = ("metadata::nautilus-icon-view-sort-by", "metadata::nautilus-icon-view-sort-reversed")
LIST_SORT = ("metadata::nautilus-list-view-sort-column", "metadata::nautilus-list-view-sort-reversed")
SORT_ALIASES = {
    "name": "name",
    "size": "size",
    "type": "type", "detailed_type": "type",
    "modification date": "mtime", "modification-date": "mtime", "mtime": "mtime", "date_modified": "mtime",
    "access date": "atime", "access-date": "atime", "atime": "atime", "date_accessed": "atime",
    "creation date": "btime", "creation-date": "btime", "btime": "btime", "date_created": "btime",
    "starred": "name",
    "trashed": "mtime", "trashed_on": "mtime", "trash-time": "mtime",
    "recency": "mtime",
}


def _gio_attrs(path, attrs):
    out = {}
    try:
        r = subprocess.run(["gio", "info", "-a", attrs, "--", path], capture_output=True, text=True, timeout=10)
    except Exception:
        return out
    for line in r.stdout.splitlines():
        m = re.match(r"\s+([\w:.\-]+):\s?(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def _gsettings(key):
    try:
        r = subprocess.run(["gsettings", "get", "org.gnome.nautilus.preferences", key],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip().strip("'") if r.returncode == 0 else ""
    except Exception:
        return ""


def _truthy(v):
    return str(v).strip().lower() in ("true", "1", "yes")


def folder_sort(folder):
    # Returns (mode, reversed, source) as Files would sort this folder.
    md = _gio_attrs(folder, "metadata::*")
    view = _gsettings("default-folder-viewer") or "icon-view"
    order = [LIST_SORT, ICON_SORT] if view == "list-view" else [ICON_SORT, LIST_SORT]
    for by_key, rev_key in order:
        if by_key in md or rev_key in md:
            by = md.get(by_key)
            rev = md.get(rev_key)
            if by is None:
                by = _gsettings("default-sort-order") or "name"
            if rev is None:
                rev = _gsettings("default-sort-in-reverse-order") or "false"
            return SORT_ALIASES.get(by.strip().lower(), "name"), _truthy(rev), by_key.split("::")[1]
    by = _gsettings("default-sort-order") or "name"
    rev = _gsettings("default-sort-in-reverse-order") or "false"
    return SORT_ALIASES.get(by.lower(), "name"), _truthy(rev), "gsettings default"


try:
    _glib = ctypes.CDLL("libglib-2.0.so.0")
    _glib.g_utf8_collate_key_for_filename.restype = ctypes.c_void_p
    _glib.g_utf8_collate_key_for_filename.argtypes = [ctypes.c_char_p, ctypes.c_ssize_t]
    _glib.g_free.argtypes = [ctypes.c_void_p]
except Exception:
    _glib = None


def name_sort_key(name):
    # Same collation Nautilus uses; names starting with '.' or '#' sort last.
    last = 1 if name[:1] in (".", "#") else 0
    if _glib is not None:
        p = _glib.g_utf8_collate_key_for_filename(name.encode("utf-8", "surrogateescape"), -1)
        if p:
            k = ctypes.string_at(p)
            _glib.g_free(p)
            return (last, k)
    return (last, tuple(natural_key(name)))


_libc = None


def birth_time(path, st):
    global _libc
    try:
        import struct
        if _libc is None:
            _libc = ctypes.CDLL(None, use_errno=True)
        buf = ctypes.create_string_buffer(256)
        if _libc.statx(-100, os.fsencode(path), 0, 0x800, buf) == 0:
            mask = struct.unpack_from("I", buf.raw, 0)[0]
            if mask & 0x800:
                sec = struct.unpack_from("q", buf.raw, 80)[0]
                nsec = struct.unpack_from("I", buf.raw, 88)[0]
                return sec + nsec / 1e9
    except Exception:
        pass
    return st.st_ctime


_TYPE_DESC = None


def type_description(path):
    # Mime type description as Files shows it ("PNG image"), from the shared-mime-info cache.
    global _TYPE_DESC
    import mimetypes
    mime = mimetypes.guess_type(path)[0] or ""
    ext = os.path.splitext(path)[1].lower()
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".tif": "image/tiff", ".tiff": "image/tiff",
            ".bmp": "image/bmp", ".webp": "image/webp", ".png": "image/png", ".gif": "image/gif"}.get(ext, mime)
    if _TYPE_DESC is None:
        _TYPE_DESC = {}
        try:
            import glob
            import xml.etree.ElementTree as ET
            lang = (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "C").split(".")[0]
            for f in glob.glob("/usr/share/mime/packages/*.xml"):
                try:
                    root = ET.parse(f).getroot()
                except Exception:
                    continue
                for mt in root.iter():
                    if not mt.tag.endswith("mime-type"):
                        continue
                    name = mt.get("type") or ""
                    if not name.startswith("image/"):
                        continue
                    plain, local = None, None
                    for c in mt:
                        if not c.tag.endswith("comment"):
                            continue
                        lg = c.get("{http://www.w3.org/XML/1998/namespace}lang")
                        if lg is None:
                            plain = c.text
                        elif lg == lang or (lang.startswith(lg) and local is None):
                            local = c.text
                    desc = local or plain
                    if desc:
                        _TYPE_DESC[name] = desc
        except Exception:
            _TYPE_DESC = {}
    return _TYPE_DESC.get(mime) or mime or ext


def sort_images(paths, mode, reversed_):
    def st(p):
        try:
            return os.stat(p)
        except OSError:
            return None
    items = []
    for p in paths:
        s = st(p)
        items.append((p, s))
    nk = lambda it: name_sort_key(os.path.basename(it[0]))
    if mode == "size":
        key = lambda it: (it[1].st_size if it[1] else -1, nk(it))
    elif mode == "type":
        key = lambda it: (type_description(it[0]).casefold(), nk(it))
    elif mode == "mtime":
        key = lambda it: (it[1].st_mtime if it[1] else 0, nk(it))
    elif mode == "atime":
        key = lambda it: (it[1].st_atime if it[1] else 0, nk(it))
    elif mode == "btime":
        key = lambda it: (birth_time(it[0], it[1]) if it[1] else 0, nk(it))
    else:
        key = nk
    items.sort(key=key, reverse=reversed_)
    return [it[0] for it in items]


def list_images(folder):
    out = []
    with os.scandir(folder) as it:
        for e in it:
            if e.is_file() and e.name.lower().endswith(IMAGE_EXTS):
                out.append(os.path.join(folder, e.name))
    mode, rev, _src = folder_sort(folder)
    return sort_images(out, mode, rev)



def load_pil(path):
    """Open an image, apply EXIF orientation. Returns (image, meta)."""
    im = Image.open(path)
    fmt = im.format
    if fmt == "MPO":
        fmt = "JPEG"
    if getattr(im, "n_frames", 1) > 1:
        im.seek(0)
    im.load()
    icc = im.info.get("icc_profile")
    try:
        src_exif = im.getexif().tobytes() if len(im.getexif()) else b""
    except Exception:
        src_exif = b""
    try:
        im2 = ImageOps.exif_transpose(im)  # reads the orientation tag
        if im2 is not None:
            im = im2
    except Exception:
        pass
    im.load()
    exif_bytes = None
    if src_exif:
        try:
            ex = Image.Exif()
            ex.load(src_exif)
            ex[0x0112] = 1  # pixels are now physically upright
            exif_bytes = ex.tobytes()
        except Exception:
            exif_bytes = None
    return im, {"format": fmt, "exif": exif_bytes, "icc": icc}


def save_pil(im, path, meta):
    """Atomically write im to path; format from extension (else original)."""
    ext = os.path.splitext(path)[1].lower()
    fmt = EXT_FORMAT.get(ext) or meta.get("format") or "PNG"
    kw = {}
    out = im
    if fmt == "JPEG":
        if im.mode not in ("RGB", "L", "CMYK"):
            out = im.convert("RGB")
        kw = {"quality": 95, "subsampling": 0}
    elif fmt == "WEBP":
        kw = {"quality": 95, "method": 6}
        if im.mode not in ("RGB", "RGBA"):
            out = im.convert("RGBA" if "A" in im.mode or "transparency" in im.info else "RGB")
    if fmt in ("JPEG", "PNG", "WEBP") and meta.get("exif"):
        kw["exif"] = meta["exif"]
    if fmt in ("JPEG", "PNG", "WEBP", "TIFF") and meta.get("icc"):
        kw["icc_profile"] = meta["icc"]
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".cropview-", suffix=ext or ".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            out.save(f, format=fmt, **kw)
        if os.path.exists(path):
            shutil.copymode(path, tmp)
        else:
            os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def home_trash(path):
    """FreeDesktop-spec move into ~/.local/share/Trash (works across filesystems)."""
    import datetime
    import urllib.parse
    base = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "Trash")
    files_dir, info_dir = os.path.join(base, "files"), os.path.join(base, "info")
    os.makedirs(files_dir, exist_ok=True)
    os.makedirs(info_dir, exist_ok=True)
    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)
    cand, n = name, 1
    while os.path.lexists(os.path.join(files_dir, cand)) or os.path.lexists(os.path.join(info_dir, cand + ".trashinfo")):
        n += 1
        cand = "%s.%d%s" % (stem, n, ext)
    info = os.path.join(info_dir, cand + ".trashinfo")
    with open(info, "w") as f:
        f.write("[Trash Info]\nPath=%s\nDeletionDate=%s\n" % (
            urllib.parse.quote(os.path.abspath(path)), datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")))
    try:
        shutil.move(path, os.path.join(files_dir, cand))
    except Exception:
        if os.path.exists(info):
            os.unlink(info)
        raise


def trash_file(path):
    """Move to Trash (recoverable). Returns (ok, error_text).
    gio trash first; on drives where gio cannot create a trash folder (e.g. the
    root-owned writable USB), fall back to the home Trash."""
    err = ""
    try:
        r = subprocess.run(["gio", "trash", "--", path], capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and not os.path.exists(path):
            return True, ""
        err = (r.stderr or r.stdout or "gio trash failed").strip()
    except Exception as e:  # gio missing etc.
        err = str(e)
    try:
        home_trash(path)
        return True, ""
    except Exception as e:
        return False, "%s; fallback: %s" % (err, e)


def pil_to_qimage(im):
    try:
        if im.mode in ("I;16", "I;16L", "I;16B", "I"):
            im = im.point(lambda i: i * (1 / 256)).convert("L")
        if im.mode == "P" or im.mode == "LA" or "transparency" in im.info:
            im = im.convert("RGBA")
        if im.mode == "RGBA":
            data = im.tobytes("raw", "RGBA")
            q = QImage(data, im.width, im.height, im.width * 4, QImage.Format_RGBA8888)
        else:
            im = im.convert("RGB")
            data = im.tobytes("raw", "RGB")
            q = QImage(data, im.width, im.height, im.width * 3, QImage.Format_RGB888)
        return q.copy()
    except Exception:
        return QImage()


# ----------------------------------------------------------------- canvas
class Canvas(QWidget):
    HIT = 8
    DRAG_START = 4   # px of movement before a drag outside crop mode starts crop mode
    FIT_MARGIN = 16  # px of dark margin left around the frame when fitted, so a crop can start outside it

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.qimage = None
        self.iw = self.ih = 0
        self.message = "No image"
        self.crop_mode = False
        self.box = None          # [x0, y0, x1, y1] in original image pixels
        self.drag = None
        self.last_pos = None
        # press outside crop mode: (widget pos, image anchor, started outside the frame)
        self.pending = None
        self._cache = None
        # zoom: None = fit to window; otherwise absolute scale (widget px per image px)
        self.zoom = None
        self.pan = [0.0, 0.0]    # top-left of the image in widget coordinates when zoomed
        self.pan_drag = None     # (last widget pos) while panning with middle button / Space+drag
        self.space_down = False
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(240, 160)
        self.setAutoFillBackground(False)

    # ---- image / geometry
    def set_image(self, im, message=""):
        self.box = None
        self.drag = None
        self.pending = None
        self._cache = None
        if im is None:
            self.qimage = None
            self.iw = self.ih = 0
            self.message = message or "No image"
        else:
            self.qimage = pil_to_qimage(im)
            self.iw, self.ih = im.width, im.height
        self.update_cursor(None)
        self.update()

    def fit_margin(self):
        # never let the margin eat the whole viewport (tiny windows)
        return max(0.0, min(float(self.FIT_MARGIN), (min(self.width(), self.height()) - 8) / 2.0))

    def fit_scale(self):
        if not self.iw:
            return 1.0
        m = self.fit_margin()
        return min(1.0, (self.width() - 2 * m) / self.iw, (self.height() - 2 * m) / self.ih)

    def scale(self):
        if not self.iw:
            return 1.0
        if self.zoom is None:
            return self.fit_scale()
        return self.zoom

    def origin(self):
        s = self.scale()
        if self.zoom is None:
            return (self.width() - self.iw * s) / 2.0, (self.height() - self.ih * s) / 2.0
        self.clamp_pan()
        return self.pan[0], self.pan[1]

    def clamp_pan(self):
        s = self.zoom if self.zoom is not None else self.fit_scale()
        for i, (view, size) in enumerate(((self.width(), self.iw), (self.height(), self.ih))):
            total = size * s
            if total <= view:
                # smaller than the view: keep it fully inside, but don't force centring
                # (so the point under the cursor stays put while zooming)
                self.pan[i] = max(0.0, min(view - total, self.pan[i]))
            else:
                self.pan[i] = max(view - total, min(0.0, self.pan[i]))

    def min_zoom(self):
        return min(self.fit_scale(), 0.10)

    MAX_ZOOM = 32.0

    def reset_zoom(self):
        self.zoom = None
        self.pan = [0.0, 0.0]
        self._cache = None
        self.update()
        self.win.update_status()

    def zoom_by(self, factor, anchor=None):
        """Multiply the zoom by factor, keeping the image point under anchor fixed."""
        if not self.iw or factor <= 0:
            return
        if anchor is None:
            anchor = QPointF(self.width() / 2.0, self.height() / 2.0)
        s0 = self.scale()
        ox, oy = self.origin()
        ix = (anchor.x() - ox) / s0
        iy = (anchor.y() - oy) / s0
        s1 = max(self.min_zoom(), min(self.MAX_ZOOM, s0 * factor))
        fit = self.fit_scale()
        if abs(s1 - s0) < 1e-9:
            return
        # zooming out from above fit snaps to fit-to-window when it reaches fit;
        # zooming out again from fit goes below fit (down to min_zoom)
        if factor < 1 and s0 > fit + 1e-9 and s1 <= fit + 1e-9:
            self.reset_zoom()
            return
        self.zoom = s1
        self.pan = [anchor.x() - ix * s1, anchor.y() - iy * s1]
        self.clamp_pan()
        self._cache = None
        self.update()
        self.win.update_status()

    def zoom_percent(self):
        return int(round(self.scale() * 100))

    def pan_by(self, dx, dy):
        if self.zoom is None:
            return
        self.pan[0] += dx
        self.pan[1] += dy
        self.clamp_pan()
        self.update()

    def can_pan(self):
        if self.zoom is None:
            return False
        s = self.zoom
        return self.iw * s > self.width() + 0.5 or self.ih * s > self.height() + 0.5

    def to_img(self, p):
        s = self.scale()
        ox, oy = self.origin()
        x = round((p.x() - ox) / s)
        y = round((p.y() - oy) / s)
        return max(0, min(self.iw, x)), max(0, min(self.ih, y))

    def to_wid(self, x, y):
        s = self.scale()
        ox, oy = self.origin()
        return QPointF(ox + x * s, oy + y * s)

    # ---- crop box logic
    def on_image(self, p):
        if not self.qimage:
            return False
        ox, oy = self.origin()
        s = self.scale()
        return ox <= p.x() <= ox + self.iw * s and oy <= p.y() <= oy + self.ih * s

    def square_from(self, a, p):
        ax, ay = a
        dx, dy = p[0] - ax, p[1] - ay
        sx = 1 if dx > 0 else -1 if dx < 0 else (1 if self.iw - ax >= ax else -1)
        sy = 1 if dy > 0 else -1 if dy < 0 else (1 if self.ih - ay >= ay else -1)
        avx = self.iw - ax if sx > 0 else ax
        avy = self.ih - ay if sy > 0 else ay
        n = min(max(abs(dx), abs(dy)), avx, avy)
        if n <= 0:
            return None
        return self.norm(ax, ay, ax + sx * n, ay + sy * n)

    @staticmethod
    def norm(x0, y0, x1, y1):
        return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]

    def rect_from(self, a, p, square):
        if square:
            return self.square_from(a, p)
        b = self.norm(a[0], a[1], p[0], p[1])
        return b if b[2] > b[0] and b[3] > b[1] else None

    def hit(self, p):
        if not self.box:
            return None
        tl = self.to_wid(self.box[0], self.box[1])
        br = self.to_wid(self.box[2], self.box[3])
        x0, y0, x1, y1 = tl.x(), tl.y(), br.x(), br.y()
        t = max(3.0, min(float(self.HIT), min(x1 - x0, y1 - y0) / 3.0))
        px, py = p.x(), p.y()
        L, R = abs(px - x0) <= t, abs(px - x1) <= t
        T, B = abs(py - y0) <= t, abs(py - y1) <= t
        inx = x0 - t <= px <= x1 + t
        iny = y0 - t <= py <= y1 + t
        if L and T: return "tl"
        if R and T: return "tr"
        if L and B: return "bl"
        if R and B: return "br"
        if T and inx: return "t"
        if B and inx: return "b"
        if L and iny: return "l"
        if R and iny: return "r"
        if x0 < px < x1 and y0 < py < y1: return "move"
        return None

    def set_crop_mode(self, on):
        self.crop_mode = on
        self.box = None
        self.drag = None
        self.pending = None
        self.update_cursor(None)
        self.update()
        self.win.crop_mode_changed()

    # ---- interaction (called by event handlers and by tests)
    def press(self, p, shift=False):
        self.pending = None
        if not self.qimage:
            return
        if not self.crop_mode:
            # remember the press; crop mode starts only if the mouse is dragged
            # (a press outside the frame anchors the crop on the nearest edge and waits
            # until the drag actually enters the frame)
            self.pending = (QPointF(p), self.to_img(p), not self.on_image(p))
            return
        pt = self.to_img(p)
        h = self.hit(p)
        self.last_pos = p
        if h == "move":
            self.drag = {"mode": "move", "start": pt, "box0": list(self.box), "h": h}
        elif h:
            self.drag = {"mode": "resize", "h": h, "box0": list(self.box)}
        else:
            self.drag = {"mode": "new", "anchor": pt, "h": None, "outside": not self.on_image(p)}
            self.box = None
        self.update_cursor(p)
        self.update()

    def move(self, p, shift=False):
        self.last_pos = p
        if self.pending is not None:
            p0, anchor, outside = self.pending
            if max(abs(p.x() - p0.x()), abs(p.y() - p0.y())) < self.DRAG_START:
                return
            if outside and not self.on_image(p):
                return           # started outside the frame: wait until the drag enters it
            self.pending = None
            self.crop_mode = True
            self.box = None
            self.drag = {"mode": "new", "anchor": anchor, "h": None}
            self.win.crop_mode_changed()
        d = self.drag
        if not d:
            self.update_cursor(p)
            return
        pt = self.to_img(p)
        if d["mode"] == "new":
            if d.get("outside"):
                if not self.on_image(p):
                    self.box = None      # still outside the frame: no rectangle yet
                else:
                    d["outside"] = False
                    self.box = self.rect_from(d["anchor"], pt, shift)
            else:
                self.box = self.rect_from(d["anchor"], pt, shift)
        elif d["mode"] == "move":
            b0 = d["box0"]
            w, h = b0[2] - b0[0], b0[3] - b0[1]
            nx = max(0, min(self.iw - w, b0[0] + pt[0] - d["start"][0]))
            ny = max(0, min(self.ih - h, b0[1] + pt[1] - d["start"][1]))
            self.box = [nx, ny, nx + w, ny + h]
        else:
            b0, hd = d["box0"], d["h"]
            if len(hd) == 2:  # corner: opposite corner is the anchor
                a = (b0[2] if "l" in hd else b0[0], b0[3] if "t" in hd else b0[1])
                nb = self.rect_from(a, pt, shift)
                if nb:
                    self.box = nb
            else:
                b = list(b0)
                if hd == "l": b[0] = min(pt[0], b[2] - 1)
                if hd == "r": b[2] = max(pt[0], b[0] + 1)
                if hd == "t": b[1] = min(pt[1], b[3] - 1)
                if hd == "b": b[3] = max(pt[1], b[1] + 1)
                self.box = b
        self.update()
        self.win.update_status()

    def release(self):
        self.pending = None      # a plain click outside crop mode does nothing
        d, self.drag = self.drag, None
        if d and d["mode"] == "new" and self.box and (self.box[2] - self.box[0] < 1 or self.box[3] - self.box[1] < 1):
            self.box = None
        self.update_cursor(self.last_pos)
        self.update()
        self.win.update_status()

    def update_cursor(self, p):
        if not (self.crop_mode and self.qimage):
            self.setCursor(Qt.ArrowCursor)
            return
        if self.drag:
            h = self.drag.get("h")
        else:
            h = self.hit(p) if p is not None else None
        self.setCursor(HANDLE_CURSORS.get(h, Qt.CrossCursor))

    def mousePressEvent(self, e):
        if e.button() == Qt.MiddleButton or (e.button() == Qt.LeftButton and self.space_down):
            self.setFocus()
            if self.can_pan():
                self.pan_drag = QPointF(e.position())
                self.setCursor(Qt.ClosedHandCursor)
            return
        if e.button() == Qt.LeftButton:
            self.setFocus()
            self.press(e.position(), bool(e.modifiers() & Qt.ShiftModifier))

    def mouseMoveEvent(self, e):
        if self.pan_drag is not None:
            d = e.position() - self.pan_drag
            self.pan_drag = QPointF(e.position())
            self.pan_by(d.x(), d.y())
            return
        self.move(e.position(), bool(e.modifiers() & Qt.ShiftModifier))

    def mouseReleaseEvent(self, e):
        if self.pan_drag is not None and e.button() in (Qt.MiddleButton, Qt.LeftButton):
            self.pan_drag = None
            self.update_cursor(e.position())
            return
        if e.button() == Qt.LeftButton:
            self.release()

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy == 0:
            dy = e.pixelDelta().y()
        if dy == 0 or not self.iw:
            e.ignore()
            return
        self.zoom_by(1.15 ** (dy / 120.0), e.position())
        e.accept()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self.space_down = True
            if self.can_pan():
                self.setCursor(Qt.OpenHandCursor)
            return
        if e.key() == Qt.Key_Shift and self.drag and self.last_pos is not None:
            self.move(self.last_pos, True)
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self.space_down = False
            if self.pan_drag is None:
                self.update_cursor(None)
            return
        if e.key() == Qt.Key_Shift and self.drag and self.last_pos is not None:
            self.move(self.last_pos, False)
        else:
            super().keyReleaseEvent(e)

    # ---- painting
    def resizeEvent(self, e):
        self._cache = None
        if self.zoom is not None:
            self.clamp_pan()
        super().resizeEvent(e)
        self.win.place_nav_buttons()

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#1e1e1e"))
        if not self.qimage or self.qimage.isNull():
            p.setPen(QColor("#aaaaaa"))
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
            return
        s = self.scale()
        ox, oy = self.origin()
        tw, th = max(1, round(self.iw * s)), max(1, round(self.ih * s))
        if s < 1.0:
            if self._cache is None or self._cache.size() != QSize(tw, th):
                self._cache = QPixmap.fromImage(self.qimage.scaled(tw, th, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
            p.drawPixmap(round(ox), round(oy), self._cache)
        elif s > 1.0:
            # zoomed in: draw only the visible part, pixel-sharp above 200%
            p.save()
            p.setClipRect(self.rect())
            vis = QRectF((0 - ox) / s, (0 - oy) / s, self.width() / s, self.height() / s)
            src = vis.adjusted(-1, -1, 1, 1).intersected(QRectF(0, 0, self.iw, self.ih))
            p.setRenderHint(QPainter.SmoothPixmapTransform, s < 2.0)
            target = QRectF(ox + src.left() * s, oy + src.top() * s, src.width() * s, src.height() * s)
            p.drawImage(target, self.qimage, src)
            p.restore()
        else:
            p.drawImage(round(ox), round(oy), self.qimage)
        if self.crop_mode and self.box:
            a = self.to_wid(self.box[0], self.box[1])
            b = self.to_wid(self.box[2], self.box[3])
            r = QRectF(a, b)
            img = QRectF(ox, oy, self.iw * s, self.ih * s)
            dim = QColor(0, 0, 0, 150)
            p.fillRect(QRectF(img.left(), img.top(), img.width(), r.top() - img.top()), dim)
            p.fillRect(QRectF(img.left(), r.bottom(), img.width(), img.bottom() - r.bottom()), dim)
            p.fillRect(QRectF(img.left(), r.top(), r.left() - img.left(), r.height()), dim)
            p.fillRect(QRectF(r.right(), r.top(), img.right() - r.right(), r.height()), dim)
            p.setPen(QPen(QColor("#000000"), 3))
            p.drawRect(r)
            p.setPen(QPen(QColor("#ffffff"), 1))
            p.drawRect(r)
            hs = 4.0
            cx, cy = (r.left() + r.right()) / 2, (r.top() + r.bottom()) / 2
            for x, y in ((r.left(), r.top()), (cx, r.top()), (r.right(), r.top()),
                         (r.left(), cy), (r.right(), cy),
                         (r.left(), r.bottom()), (cx, r.bottom()), (r.right(), r.bottom())):
                p.setPen(QPen(QColor("#000000"), 1))
                p.setBrush(QColor("#ffffff"))
                p.drawRect(QRectF(x - hs, y - hs, 2 * hs, 2 * hs))
            label = "%d \u00d7 %d" % (self.box[2] - self.box[0], self.box[3] - self.box[1])
            fm = p.fontMetrics()
            lw, lh = fm.horizontalAdvance(label) + 12, fm.height() + 6
            ly = r.top() - lh - 6 if r.top() - lh - 6 >= 0 else r.top() + 6
            lr = QRectF(max(0.0, r.left()), ly, lw, lh)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRoundedRect(lr, 3, 3)
            p.setPen(QColor("#ffffff"))
            p.drawText(lr, Qt.AlignCenter, label)


class NavButton(QToolButton):
    """Semi-transparent rounded chevron button overlaid on the image edge."""
    W, H = 40, 76

    def __init__(self, direction, parent):
        super().__init__(parent)
        self.direction = direction          # -1 = previous (left), +1 = next (right)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.ArrowCursor)
        self.setToolTip("Previous image (Left)" if direction < 0 else "Next image (Right)")
        self.setAttribute(Qt.WA_Hover, True)

    # swallow mouse events even when disabled, so a press here never starts a drag-to-crop
    def mousePressEvent(self, e):
        if self.isEnabled():
            super().mousePressEvent(e)
        else:
            e.accept()

    def mouseMoveEvent(self, e):
        if self.isEnabled():
            super().mouseMoveEvent(e)
        else:
            e.accept()

    def mouseReleaseEvent(self, e):
        if self.isEnabled():
            super().mouseReleaseEvent(e)
        else:
            e.accept()

    def mouseDoubleClickEvent(self, e):
        if self.isEnabled():
            super().mouseDoubleClickEvent(e)
        else:
            e.accept()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        enabled = self.isEnabled()
        hover = enabled and self.underMouse() and not self.isDown()
        alpha = (200 if self.isDown() else 170 if hover else 125) if enabled else 55
        path = QPainterPath()
        path.addRoundedRect(r, 10, 10)
        p.fillPath(path, QColor(20, 20, 20, alpha))
        # light outline keeps the button visible on dark images
        p.setPen(QPen(QColor(255, 255, 255, 110 if enabled else 35), 1.2))
        p.drawPath(path)
        cx, cy = r.center().x(), r.center().y()
        dx, dy = 7.0, 13.0
        chev = QPainterPath()
        if self.direction < 0:
            chev.moveTo(cx + dx / 2, cy - dy)
            chev.lineTo(cx - dx / 2, cy)
            chev.lineTo(cx + dx / 2, cy + dy)
        else:
            chev.moveTo(cx - dx / 2, cy - dy)
            chev.lineTo(cx + dx / 2, cy)
            chev.lineTo(cx - dx / 2, cy + dy)
        pen = QPen(QColor(255, 255, 255, 235 if enabled else 70), 3.2)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(chev)


# ------------------------------------------------------------ main window
class Viewer(QMainWindow):
    def __init__(self, path=None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.files = []
        self.index = -1
        self.img = None
        self.meta = {}
        self.dirty = False
        self.canvas = Canvas(self)
        self.setCentralWidget(self.canvas)
        self.status_label = QLabel()
        self.status_label.setContentsMargins(6, 0, 6, 0)
        sb = QStatusBar()
        sb.setSizeGripEnabled(False)
        sb.addWidget(self.status_label, 1)
        self.setStatusBar(sb)
        self._build_actions()
        self.btn_prev = NavButton(-1, self.canvas)
        self.btn_next = NavButton(1, self.canvas)
        self.btn_prev.clicked.connect(lambda: self.navigate(-1))
        self.btn_next.clicked.connect(lambda: self.navigate(1))
        self.place_nav_buttons()
        self.resize(1200, 820)
        if path:
            self.open_path(path)
        else:
            self.refresh()

    # ---- UI construction
    def _act(self, text, keys, slot, icons=(), tip=None, checkable=False):
        a = QAction(text, self)
        for n in icons:
            ic = QIcon.fromTheme(n)
            if not ic.isNull():
                a.setIcon(ic)
                break
        if keys:
            a.setShortcuts([QKeySequence(k) if isinstance(k, str) else QKeySequence(k) for k in keys])
        a.setShortcutContext(Qt.WindowShortcut)
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        hint = ", ".join(QKeySequence(k).toString() for k in keys[:2]) if keys else ""
        a.setToolTip("%s%s" % (tip or text, " (%s)" % hint if hint else ""))
        return a

    def _build_actions(self):
        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setIconSize(QSize(20, 20))
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        self.act_prev = self._act("Prev", [Qt.Key_Left], lambda: self.navigate(-1), ["go-previous"], "Previous image")
        self.act_next = self._act("Next", [Qt.Key_Right], lambda: self.navigate(1), ["go-next"], "Next image")
        self.act_crop = self._act("Crop", [Qt.Key_C], self.toggle_crop, ["transform-crop", "edit-cut"], "Crop mode", True)
        self.act_ccw = self._act("Rotate \u21ba", [Qt.Key_L, Qt.SHIFT | Qt.Key_R], lambda: self.transform("ccw"),
                                 ["object-rotate-left"], "Rotate counter-clockwise")
        self.act_cw = self._act("Rotate \u21bb", [Qt.Key_R], lambda: self.transform("cw"),
                                ["object-rotate-right"], "Rotate clockwise")
        self.act_flip = self._act("Flip", [Qt.Key_H], lambda: self.transform("flip"),
                                  ["object-flip-horizontal"], "Flip horizontal")
        self.act_save = self._act("Save", [QKeySequence.Save], self.do_save, ["document-save"], "Save (overwrite)")
        self.act_saveas = self._act("Save As\u2026", [QKeySequence.SaveAs], self.do_save_as, ["document-save-as"], "Save As")
        self.act_delete = self._act("Delete", [Qt.Key_Delete], self.delete_current, ["user-trash", "edit-delete"], "Move to Trash")
        for a in (self.act_prev, self.act_next, None, self.act_crop, self.act_ccw, self.act_cw, self.act_flip,
                  None, self.act_save, self.act_saveas, None, self.act_delete):
            if a is None:
                tb.addSeparator()
            else:
                tb.addAction(a)
        for w in tb.findChildren(QWidget):
            w.setFocusPolicy(Qt.NoFocus)
        # window-level actions without toolbar buttons
        self.act_apply = self._act("Apply crop", [Qt.Key_Return, Qt.Key_Enter], self.apply_crop)
        self.act_cancel = self._act("Cancel crop", [Qt.Key_Escape], self.cancel_crop)
        self.act_open = self._act("Open", [QKeySequence.Open], self.open_dialog)
        self.act_quit = self._act("Close", [QKeySequence.Quit, QKeySequence.Close], self.close)
        self.act_fit = self._act("Fit", [Qt.Key_0, Qt.Key_F], self.canvas.reset_zoom)
        self.act_zin = self._act("Zoom in", [Qt.Key_Plus, Qt.Key_Equal, Qt.CTRL | Qt.Key_Plus], lambda: self.canvas.zoom_by(1.15))
        self.act_zout = self._act("Zoom out", [Qt.Key_Minus, Qt.CTRL | Qt.Key_Minus], lambda: self.canvas.zoom_by(1 / 1.15))
        for a in (self.act_fit, self.act_zin, self.act_zout):
            self.addAction(a)
        self.act_home = self._act("First", [Qt.Key_Home], lambda: self.goto(0))
        self.act_end = self._act("Last", [Qt.Key_End], lambda: self.goto(len(self.files) - 1))
        for a in (self.act_apply, self.act_cancel, self.act_open, self.act_quit, self.act_home, self.act_end):
            self.addAction(a)
        self.act_apply.setEnabled(False)
        self.act_cancel.setEnabled(False)

    # ---- overridable dialogs (replaced in tests)
    def ask_unsaved(self):
        name = os.path.basename(self.files[self.index]) if 0 <= self.index < len(self.files) else "This image"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Unsaved changes")
        box.setText('"%s" has unsaved changes.' % name)
        box.setInformativeText("Save overwrites the original file.")
        b_save = box.addButton("Save", QMessageBox.AcceptRole)
        b_as = box.addButton("Save As\u2026", QMessageBox.ActionRole)
        b_dis = box.addButton("Discard", QMessageBox.DestructiveRole)
        b_can = box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(b_save)
        box.setEscapeButton(b_can)
        box.exec()
        c = box.clickedButton()
        return {b_save: "save", b_as: "saveas", b_dis: "discard"}.get(c, "cancel")

    def confirm_delete(self, path):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Delete image")
        box.setText('Delete "%s"?' % os.path.basename(path))
        box.setInformativeText("The file will be moved to the Trash.")
        yes = box.addButton("Delete", QMessageBox.DestructiveRole)
        no = box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(yes)
        box.setEscapeButton(no)
        box.exec()
        return box.clickedButton() is yes

    def pick_save_path(self, default):
        flt = "Images (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif)"
        path, _ = QFileDialog.getSaveFileName(self, "Save As", default, flt)
        return path or None

    def pick_open_path(self):
        flt = "Images (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif)"
        path, _ = QFileDialog.getOpenFileName(self, "Open image", self.current_dir(), flt)
        return path or None

    def show_error(self, text):
        QMessageBox.warning(self, APP_NAME, text)

    # ---- state / display
    def current_path(self):
        return self.files[self.index] if 0 <= self.index < len(self.files) else None

    def current_dir(self):
        p = self.current_path()
        return os.path.dirname(p) if p else os.path.expanduser("~")

    def refresh(self):
        self.update_status()

    def place_nav_buttons(self):
        c = self.canvas
        m = 10
        y = max(0, (c.height() - NavButton.H) // 2)
        self.btn_prev.move(m, y)
        self.btn_next.move(max(m, c.width() - NavButton.W - m), y)
        self.btn_prev.raise_()
        self.btn_next.raise_()

    def update_status(self):
        p = self.current_path()
        if not p:
            self.status_label.setText("No images")
            self.setWindowTitle(APP_NAME)
        else:
            parts = [os.path.basename(p), "%d/%d" % (self.index + 1, len(self.files))]
            if self.img is not None:
                parts.append("%d \u00d7 %d" % (self.img.width, self.img.height))
            text = "   \u2502   ".join(parts)
            c = self.canvas
            if c.crop_mode:
                if c.box:
                    text += "   \u2502   crop %d \u00d7 %d at (%d, %d)" % (c.box[2] - c.box[0], c.box[3] - c.box[1], c.box[0], c.box[1])
                else:
                    text += "   \u2502   crop: drag a box (Shift = square, Enter = apply, Esc = cancel)"
            if self.img is not None and c.zoom is not None:
                text += "   \u2502   zoom %d%%" % c.zoom_percent()
            if self.dirty:
                text += '   \u2502   <span style="color:#ffb454">\u25cf modified</span>'
            self.status_label.setText(text)
            self.setWindowTitle("%s%s \u2014 %d/%d \u2014 %s" % ("\u25cf " if self.dirty else "", os.path.basename(p),
                                                              self.index + 1, len(self.files), APP_NAME))
        self.act_save.setEnabled(self.dirty)
        self.act_prev.setEnabled(self.index > 0)
        self.act_next.setEnabled(0 <= self.index < len(self.files) - 1)
        # side arrows: grayed at the ends, with one image, with none, and while cropping
        cropping = self.canvas.crop_mode
        self.btn_prev.setEnabled(self.index > 0 and not cropping)
        self.btn_next.setEnabled(0 <= self.index < len(self.files) - 1 and not cropping)
        has = self.img is not None
        for a in (self.act_crop, self.act_ccw, self.act_cw, self.act_flip, self.act_saveas):
            a.setEnabled(has)
        self.act_delete.setEnabled(self.current_path() is not None)
        self.act_apply.setEnabled(self.canvas.crop_mode and self.canvas.box is not None)

    def crop_mode_changed(self):
        self.act_crop.blockSignals(True)
        self.act_crop.setChecked(self.canvas.crop_mode)
        self.act_crop.blockSignals(False)
        self.act_cancel.setEnabled(self.canvas.crop_mode)
        self.update_status()

    def load_current(self):
        p = self.current_path()
        self.dirty = False
        if p is None:
            self.img = None
            self.canvas.set_image(None, "No images in this folder")
        else:
            try:
                self.img, self.meta = load_pil(p)
                self.canvas.set_image(self.img)
            except Exception as e:
                self.img = None
                self.canvas.set_image(None, "Can't open %s\n%s" % (os.path.basename(p), e))
        self.canvas.zoom = None
        self.canvas.pan = [0.0, 0.0]
        self.canvas.set_crop_mode(self.canvas.crop_mode and self.img is not None)
        self.update_status()

    def resort_files(self, keep="current"):
        """Re-read the folder's Files sort order and re-sort, staying on the same file."""
        p = self.current_path() if keep == "current" else keep
        folder = os.path.dirname(p) if p else (os.path.dirname(self.files[0]) if self.files else None)
        if not folder:
            return
        try:
            mode, rev, _src = folder_sort(folder)
            self.files = sort_images(self.files, mode, rev)
        except Exception:
            return
        if p in self.files:
            self.index = self.files.index(p)
        self.update_status()

    def open_path(self, path):
        if path.startswith("file://"):
            path = QUrl(path).toLocalFile()
        path = os.path.abspath(os.path.expanduser(path))
        try:
            self.files = list_images(os.path.dirname(path))
        except OSError:
            self.files = []
        if path not in self.files and os.path.isfile(path):
            self.files.append(path)
            mode, rev, _src = folder_sort(os.path.dirname(path))
            self.files = sort_images(self.files, mode, rev)
        self.index = self.files.index(path) if path in self.files else -1
        self.load_current()

    def open_dialog(self):
        if not self.resolve_unsaved(closing=False):
            return
        p = self.pick_open_path()
        if p:
            self.open_path(p)

    # ---- navigation
    def navigate(self, delta):
        self.goto(self.index + delta)

    def goto(self, new):
        if not self.files or new == self.index or not (0 <= new < len(self.files)):
            return
        if not self.resolve_unsaved(closing=False):
            return
        self.index = new
        self.load_current()

    def resolve_unsaved(self, closing):
        """True when it is OK to leave the current image / close the window."""
        if not self.dirty:
            return True
        choice = self.ask_unsaved()
        if choice == "discard":
            self.dirty = False
            return True
        if choice == "save":
            ok = self.do_save()
        elif choice == "saveas":
            ok = self.do_save_as()
        else:
            return False
        # after saving we stay on the saved image, except when closing the window
        return bool(ok) and closing

    def closeEvent(self, e):
        if self.resolve_unsaved(closing=True):
            e.accept()
        else:
            e.ignore()

    # ---- editing
    def toggle_crop(self):
        if self.img is None:
            self.act_crop.setChecked(False)
            return
        self.canvas.set_crop_mode(not self.canvas.crop_mode)

    def cancel_crop(self):
        if self.canvas.crop_mode:
            self.canvas.set_crop_mode(False)

    def apply_crop(self):
        c = self.canvas
        if not (c.crop_mode and c.box and self.img is not None):
            return
        x0, y0, x1, y1 = c.box
        self.img = self.img.crop((x0, y0, x1, y1))
        self.dirty = True
        c.set_image(self.img)
        c.set_crop_mode(False)

    def transform(self, kind):
        if self.img is None:
            return
        op = {"cw": Image.Transpose.ROTATE_270, "ccw": Image.Transpose.ROTATE_90,
              "flip": Image.Transpose.FLIP_LEFT_RIGHT}[kind]
        self.img = self.img.transpose(op)
        self.dirty = True
        self.canvas.set_image(self.img)
        self.canvas.set_crop_mode(False)
        self.update_status()

    # ---- saving
    def _write(self, path):
        try:
            save_pil(self.img, path, self.meta)
            return True
        except Exception as e:
            self.show_error("Could not save %s:\n%s" % (os.path.basename(path), e))
            return False

    def do_save(self):
        p = self.current_path()
        if p is None or self.img is None or not self.dirty:
            return False
        if not self._write(p):
            return False
        self.load_current()  # show what is really on disk
        self.resort_files()
        return True

    def do_save_as(self):
        p = self.current_path()
        if p is None or self.img is None:
            return False
        target = self.pick_save_path(p)
        if not target:
            return False
        if not os.path.splitext(target)[1]:
            target += os.path.splitext(p)[1] or ".png"
        target = os.path.abspath(target)
        if not self._write(target):
            return False
        self.open_path(target)
        return True

    # ---- delete
    def delete_current(self):
        p = self.current_path()
        if p is None:
            return
        if not self.confirm_delete(p):
            return
        ok, err = trash_file(p)
        if not ok:
            self.show_error("Could not move %s to the Trash:\n%s" % (os.path.basename(p), err))
            return
        after = self.files[self.index + 1] if self.index + 1 < len(self.files) else None
        before = self.files[self.index - 1] if self.index > 0 else None
        del self.files[self.index]
        self.resort_files(keep=None)
        if after in self.files:
            self.index = self.files.index(after)
        elif before in self.files:
            self.index = self.files.index(before)
        elif self.files:
            self.index = 0
        else:
            self.index = -1
        self.load_current()


def main():
    app = QApplication(sys.argv)
    QGuiApplication.setDesktopFileName("cropview")
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    try:
        theme = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "icon-theme"],
                               capture_output=True, text=True, timeout=3).stdout.strip().strip("'")
        if theme:
            QIcon.setThemeName(theme)
    except Exception:
        pass
    pal = QPalette()
    for role, col in ((QPalette.Window, "#2b2b2b"), (QPalette.WindowText, "#e6e6e6"), (QPalette.Base, "#1e1e1e"),
                      (QPalette.AlternateBase, "#2b2b2b"), (QPalette.Text, "#e6e6e6"), (QPalette.Button, "#383838"),
                      (QPalette.ButtonText, "#e6e6e6"), (QPalette.ToolTipBase, "#383838"),
                      (QPalette.ToolTipText, "#e6e6e6"), (QPalette.Highlight, "#3584e4"),
                      (QPalette.HighlightedText, "#ffffff")):
        pal.setColor(role, QColor(col))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#777777"))
    pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor("#777777"))
    app.setPalette(pal)
    path = sys.argv[1] if len(sys.argv) > 1 else None
    w = Viewer(path)
    w.show()
    w.canvas.setFocus()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

