# SPDX-License-Identifier: MIT
# The Bluetooth mouse as an LVGL pointer, next to the touch panel (docs/companion.md, mouse).
# display_driver registers it on V13LINK, so every application gets it:
#
#   from cclink import pointer
#   indev = pointer.register(800, 480)   # the screen's size; the cursor shows at the first move
#
# On an ESP32 with its own BLE (path B) the mouse comes from blehid.input instead, with the
# same API: pointer.register(480, 480, source=blehid.input).
#
# Left button: press (click, drag, long press as with a finger). Wheel: scrolls the scrollable
# object under the cursor. Right, middle, back, forward: input.mouse() for the application.
# The cursor is hidden until the mouse moves and again when the mouse disconnects.
import lvgl as lv

WHEEL_STEP = 40  # pixels a wheel step scrolls

# the arrow, 12 x 19: X outline (black), . fill (white), space transparent
_ARROW = (
    "X           ",
    "XX          ",
    "X.X         ",
    "X..X        ",
    "X...X       ",
    "X....X      ",
    "X.....X     ",
    "X......X    ",
    "X.......X   ",
    "X........X  ",
    "X.........X ",
    "X......XXXXX",
    "X...X..X    ",
    "X..XX..X    ",
    "X.X  X..X   ",
    "XX   X..X   ",
    "X     X..X  ",
    "      X..X  ",
    "       XX   ",
)

# src: the input module (cclink.input or blehid.input); link: the companion's, polled by _read
_st = {"indev": None, "cursor": None, "dsc": None, "shown": False, "moves": 0, "src": None,
       "link": None}


def _arrow_dsc():
    w, h = len(_ARROW[0]), len(_ARROW)
    buf = bytearray(w * h * 4)  # ARGB8888: B, G, R, A in memory
    for y, row in enumerate(_ARROW):
        for x, c in enumerate(row):
            if c != " ":
                v = 0 if c == "X" else 255
                i = (y * w + x) * 4
                buf[i] = buf[i + 1] = buf[i + 2] = v
                buf[i + 3] = 255
    return lv.image_dsc_t({
        "header": {"magic": lv.IMAGE_HEADER_MAGIC, "cf": lv.COLOR_FORMAT.ARGB8888, "w": w, "h": h,
                   "stride": w * 4},
        "data_size": len(buf),
        "data": buf,
    }), buf


def _scrollable(obj):
    while obj is not None:
        if obj.has_flag(lv.obj.FLAG.SCROLLABLE) and (obj.get_scroll_top() > 0 or obj.get_scroll_bottom() > 0):
            return obj
        obj = obj.get_parent()
    return None


def _scroll(x, y, steps):
    p = lv.point_t({"x": x, "y": y})
    obj = _scrollable(lv.indev_search_obj(lv.screen_active(), p))
    if obj is not None:
        obj.scroll_by(0, steps * WHEEL_STEP, True)  # animated (LV_ANIM_ON)


def _read(indev, data):
    I = _st["src"]
    L = _st["link"]
    if L is not None:
        try:
            lk = L.default()
            lk.poll(0)  # a busy program may not read the link; does nothing inside another read
            lk.keepalive()  # ... nor bring it back once lost
        except Exception:
            pass  # a lost link is the program's business; the pointer just stops
    x, y, b = I.mouse()
    data.point.x = x
    data.point.y = y
    data.state = lv.INDEV_STATE.PRESSED if b & 1 else lv.INDEV_STATE.RELEASED
    c = _st["cursor"]
    m = I.mouse_moves()
    if m != _st["moves"]:
        _st["moves"] = m
        if not _st["shown"] and c is not None:
            c.remove_flag(lv.obj.FLAG.HIDDEN)
            _st["shown"] = True
    w = I.wheel()
    if w:
        _scroll(x, y, w)
    if L is None:
        I.poll()  # blehid.input: its callbacks run here, in LVGL's thread (last: one may raise)


def _device(kind, connected, addr, name):
    if kind == 3 and not connected and _st["cursor"] is not None:
        _st["cursor"].add_flag(lv.obj.FLAG.HIDDEN)
        _st["shown"] = False


def register(width, height, disp=None, source=None):
    """Make the mouse an LVGL pointer on disp (the default display) of width x height. Never
    raises for a missing companion: the mouse comes when the companion answers. source: the input
    module, cclink.input (default) or blehid.input."""
    if source is None:
        from . import input as source
        from . import link

        _st["link"] = link
    else:
        _st["link"] = None
    _st["src"] = I = source
    I.mouse_area(width, height)
    I.on_device = I.on_device or _device
    try:
        I.enable(mouse=True)
    except OSError:
        pass
    indev = lv.indev_create()
    indev.set_type(lv.INDEV_TYPE.POINTER)
    indev.set_read_cb(_read)
    if disp is not None:
        indev.set_display(disp)
    if _st["dsc"] is None:
        _st["dsc"] = _arrow_dsc()  # kept: LVGL reads the pixels while it draws
    cur = lv.image(lv.layer_sys())
    cur.set_src(_st["dsc"][0])
    cur.add_flag(lv.obj.FLAG.HIDDEN)
    indev.set_cursor(cur)
    _st["indev"], _st["cursor"], _st["shown"], _st["moves"] = indev, cur, False, I.mouse_moves()
    return indev
