Crop View - minimal image viewer / cropper
==========================================
Files
  App:       ~/.local/opt/cropview/cropview.py   (Python + PySide6 + Pillow, venv in ./venv)
  Launcher:  ~/.local/bin/cropview
  Menu entry: ~/.local/share/applications/cropview.desktop
  Tests:     ~/.local/opt/cropview/tests/   (QT_QPA_PLATFORM=offscreen ./venv/bin/python -m pytest tests)

Keys
  Left / Right        previous / next image in the same folder (natural, case-insensitive name sort)
  Home / End          first / last image

Folder order (prev/next)
  Crop View follows the sort order Files (Nautilus) uses for that folder:
  per-folder metadata nautilus-icon-view-sort-by / nautilus-icon-view-sort-reversed
  (list view: nautilus-list-view-sort-column / -sort-reversed, used if the icon-view
  keys are missing and Files' default viewer is the list view), otherwise the
  Files defaults (default-sort-order, default-sort-in-reverse-order).
  Supported: name (Files' collation, natural and case-insensitive), modification date,
  size (smallest first), type (type description, then name), access date, creation date;
  reversed is honoured. Starred falls back to name. The order is re-read when a folder
  is opened and after a save or delete; after a save or delete the same image (or the
  next one) stays displayed. Files does not record whether a folder was last shown in
  icon or list view, so if the two views were given different sorts, the default
  viewer's sort is used.
  C                   enter / leave crop mode (also the Crop toolbar button)
  click-drag          dragging on the image while not in crop mode starts crop mode
                      with the box anchored where you pressed (Shift = square). A plain
                      click, or a press in the empty area beside the image, does nothing.
    drag              draw a box; hold Shift to make it a square
    drag edges/corners   resize the box (Shift on a corner keeps it square)
    drag inside       move the box
    Enter / keypad Enter   apply the crop
    Esc               cancel crop mode
  R / Shift+R         rotate clockwise / counter-clockwise   (L also rotates counter-clockwise)
  H                   flip horizontal
  Ctrl+S              Save (overwrite the file)
  Ctrl+Shift+S        Save As (system file dialog)
  Delete              confirm, then move the file to the Trash and show the next image
  Ctrl+O              open another image
  Ctrl+Q / Ctrl+W     close

Edits (crop, rotate, flip) are kept in memory and marked with a dot in the title
and "modified" in the status bar. Leaving the image (arrows, Home/End, open) or closing the
window asks: Save / Save As / Discard / Cancel. After Save or Save As you stay on the saved image.

Saving: original format is kept; JPEG quality 95 (4:4:4); WebP quality 95; EXIF and ICC profile
are kept where the format allows (EXIF orientation is reset to 1 because pixels are rotated).
GIF: first frame only.

Delete -> Trash: uses "gio trash". The /media/eallen/writable drive is root-owned so gio can't
make a trash folder there; in that case the file goes to ~/.local/share/Trash (Files > Trash >
Restore puts it back in its original folder).

Make Crop View the default for images
  Already done for png, jpeg, webp, bmp, tiff, gif. Previous defaults are recorded in
  ~/.local/opt/cropview/previous-defaults.txt

Revert the defaults
  Easiest, restores the exact earlier file:
      cp ~/.local/opt/cropview/mimeapps.list.backup ~/.config/mimeapps.list
  Or set each type by hand (values are in previous-defaults.txt), e.g.:
      xdg-mime default org.gnome.eog.desktop image/png image/jpeg image/bmp image/gif
      xdg-mime default ai.storyteller.photocraft.desktop image/webp
      xdg-mime default org.gnome.Evince.desktop image/tiff
  (Files > right click > Properties > Open With also works.)

Uninstall (optional)
  rm -rf ~/.local/opt/cropview ~/.local/bin/cropview ~/.local/share/applications/cropview.desktop
  update-desktop-database ~/.local/share/applications


Side arrow buttons
  Previous / next buttons sit on the left and right edges of the image area, vertically
  centred. They do exactly what Left / Right do (including the unsaved-changes prompt and
  the folder's Files sort order). They are grayed out at the first / last image, when the
  folder has one image or none, and while crop mode is active (apply with Enter or cancel
  with Esc first). They never take keyboard focus, and clicking them never starts a crop.

Zoom
  Mouse wheel up       zoom in, anchored on the pointer (the image point under the mouse stays there)
  Mouse wheel down     zoom out (about 1.15x per notch; touchpad scrolling is proportional)
                       Zooming out from above fit snaps back to fit-to-window; wheeling out again
                       from fit goes below fit, down to 10%. Maximum is 3200%.
  + / =                zoom in (around the centre)
  -                    zoom out (around the centre)
  0 or F               reset to fit-to-window
  Middle-drag          pan when zoomed in past the window
  Space + left-drag    pan when zoomed in past the window
  A plain left-drag still starts a crop, as before. The zoom level is shown in the status bar
  while it is not fit. Zoom resets to fit when you move to another image. Cropping works at any
  zoom level and maps to the true image pixels.
