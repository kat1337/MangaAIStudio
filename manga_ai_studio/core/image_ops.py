"""Pure pixel + geometry math for page image ops (plan 05-02, PROJ-04).

Per D-10 the Qt EVENT DISPATCH lives in ``gui/canvas.py``; this module holds
only pure functions of ``(numpy arrays, list[PageBox])`` so
``tests/test_core/test_image_ops.py`` can exercise every transform headless —
no QWidget, no display, safe to call from the apply path (plans 05-06/05-07)
and from any worker thread. This module owns ALL pixel and geometry math for
rotate / crop / resize / levels / curves; the GUI owns interaction only.

The mask boundary (D-18): inputs and outputs use the BINARY mask form
``(H, W)`` uint8 (0/255) produced by ``mask_editor.mask_to_numpy_binary`` and
consumed by ``mask_editor.numpy_binary_to_mask_qimage`` — this module never
sees a QImage and never re-implements the mask bridges.

Data invariants (CONTEXT D-15/D-17/D-18; RESEARCH Pitfall 2/3):
- Geometry transforms (rotate/crop/resize) carry the mask AND every box's
  bbox AND ``TextBlock.lines`` quad polygons along with the page image
  (D-15/D-17); levels is geometry-free — pixels only, mask/boxes untouched.
- Phase 8 per-box field policy (RESEARCH §6.5 Pitfall 13, option b): every
  geometry rebuild CARRIES ``inpaint_override`` and ``style`` onto the new
  PageBox (user intent / typesetting — the explicit constructor field lists
  would otherwise silently drop them) and DELIBERATELY INVALIDATES the
  per-box ``mask``/``std_dev`` (a rotated/scaled std-dev/border relation is
  stale; the refit happens on the next fit trigger).
- Every transform returns ``.copy()``-detached arrays (Pitfall 2).
- Every box transform builds a NEW ``PageBox`` with a fresh ``TextBlock``
  and a fresh ``lines`` list; the inputs — the vendored ``@frozen`` ``Box``
  and the caller's ``payload.lines`` — are NEVER mutated (Pitfall 3), so the
  results are safe to push onto the undo stacks (plan 05-04) before the GUI
  applies them.
- Rotation convention (Pitfall 4): ONE convention for image, mask, and
  geometry — ``k=-1`` = 90° CW, ``k=1`` = 90° CCW, ``k=2`` = 180°
  (``np.rot90`` semantics; the box math mirrors it: CW ``(x,y) -> (h-1-y, x)``,
  CCW ``(x,y) -> (y, w-1-x)``, 180 ``(x,y) -> (w-1-x, h-1-y)``).

Security:
    - Every public transform validates its inputs BEFORE any work
      (image_io.py:65-72 discipline): image ``(H,W,3)`` uint8, mask ``(H,W)``
      uint8, matching dims — a malformed or oversized array raises ValueError
      before numpy/PIL allocation (T-05-06 DoS mitigation; page dims are
      additionally capped by ``MAX_IMAGE_DIMENSION`` at load, canvas.py:79).
    - ``levels_lut`` guarantees a monotone non-decreasing LUT even for
      ``white <= black`` (T-05-07) — no inverted map can ever render.
    - No in-place mutation paths exist (T-05-08): every box/line transform
      returns fresh objects; ``test_rotate_transforms_all`` locks the
      originals-untouched contract.
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

import panelcleaner.image_ops as _pc_image_ops

from manga_ai_studio.core.box_model import PageBox
from panelcleaner.comic_text_detector.utils.textblock import TextBlock
from panelcleaner.structures import Box


def _validate_image_mask(image_rgb: np.ndarray, mask_bin: np.ndarray) -> None:
    """Validate the (H,W,3) uint8 image + (H,W) uint8 binary-mask pair.

    Mirrors the input-validation-before-work discipline of
    ``core/image_io.py`` (T-02-01 boundary); every public page transform
    calls this first so malformed/oversized arrays raise ValueError before
    any numpy/PIL allocation (T-05-06).
    """
    if (
        image_rgb.ndim != 3
        or image_rgb.shape[2] != 3
        or image_rgb.dtype != np.uint8
    ):
        raise ValueError("expected (H,W,3) uint8 RGB")
    if mask_bin.ndim != 2 or mask_bin.dtype != np.uint8:
        raise ValueError("expected (H,W) uint8 binary mask")
    if mask_bin.shape[0] != image_rgb.shape[0] or mask_bin.shape[1] != image_rgb.shape[1]:
        raise ValueError("mask and image must have the same (H, W)")


# ---------------------------------------------------------------------------
# Rotation (TRACER op, plan 05-02 Task 1) — D-10 90° steps, D-15/D-17 geometry
# ---------------------------------------------------------------------------


def _rotate_point(x: int, y: int, w: int, h: int, k: int) -> tuple[int, int]:
    """Rotate a single point 90°*k around the ``(w, h)`` page origin (D-10).

    One convention for image, mask, AND geometry (RESEARCH Pitfall 4), derived
    from ``np.rot90`` semantics with the origin at the top-left:
        k=-1 (90° CW):   (h-1-y, x)
        k=1  (90° CCW):  (y, w-1-x)
        k=2  (180°):     (w-1-x, h-1-y)
        else:            identity
    ``w``/``h`` are the PRE-rotation image dims.
    """
    if k == -1:
        return h - 1 - y, x
    if k == 1:
        return y, w - 1 - x
    if k == 2:
        return w - 1 - x, h - 1 - y
    return x, y


def transform_box(box: Box, w: int, h: int, k: int) -> Box:
    """Rotate a ``Box`` bbox by 90°*k and normalize the corner order.

    Rotating an axis-aligned rect maps its corners onto corners of the
    rotated rect; the result is normalized back to ``(min, min, max, max)``
    x/y order. Builds a NEW ``@frozen`` ``Box`` — the input is NEVER mutated
    (D-14 composition discipline; Pitfall 3).
    """
    x1, y1, x2, y2 = box.as_tuple
    nx1, ny1 = _rotate_point(x1, y1, w, h, k)
    nx2, ny2 = _rotate_point(x2, y2, w, h, k)
    return Box(min(nx1, nx2), min(ny1, ny2), max(nx1, nx2), max(ny1, ny2))


def transform_lines(lines: list, w: int, h: int, k: int) -> list:
    """Rotate each ``TextBlock.lines`` quad (4 points) by 90°*k — D-17.

    Returns a NEW list of NEW quads; the input list and its quads are NEVER
    touched in place (Pitfall 3 — no in-place path exists; grepped by the
    plan's acceptance gate). ``None`` lines (a never-examined TextBlock)
    become ``[]``.
    """
    if lines is None:
        return []
    return [
        [list(_rotate_point(px, py, w, h, k)) for px, py in quad] for quad in lines
    ]


def transform_box_payload(pagebox: PageBox, w: int, h: int, k: int) -> PageBox:
    """Rotate one ``PageBox`` into a fresh box + payload (D-15/D-17/D-18).

    The returned ``PageBox`` carries the transformed bbox and, when a payload
    exists, a fresh ``TextBlock`` whose ``xyxy`` matches the new bbox and
    whose ``lines`` are the transformed quads. ``vertical``/``language``/
    ``font_size``/``text``/``translation`` are copied (text may be a str OR a
    list — whichever it is, it is copied, never joined); the Phase 4 peer
    fields ``edited``/``bubble_no``/``manual_override`` ride along unchanged.
    Phase 8 field policy (RESEARCH §6.5 option b): ``inpaint_override`` and
    ``style`` are carried (user intent / typesetting — cheap to preserve),
    while the per-box ``mask``/``std_dev`` are DELIBERATELY invalidated — a
    rotated std-dev/border relation is stale, and the refit happens on the
    next fit trigger. A payload-None box produces a payload-None PageBox with
    the transformed box. The input PageBox and its payload are NEVER mutated
    — the fresh objects are undo-snapshot-safe (Pitfall 3).
    """
    new_box = transform_box(pagebox.box, w, h, k)
    payload = pagebox.payload
    if payload is None:
        return PageBox(
            box=new_box,
            origin=pagebox.origin,
            inpaint_override=pagebox.inpaint_override,
            style=pagebox.style,
            mask=None,
            std_dev=None,
            fill_color=None,
        )
    text = payload.text
    if isinstance(text, list):
        text = list(text)
    fresh = TextBlock(
        xyxy=list(new_box.as_tuple),
        lines=transform_lines(payload.lines, w, h, k),
        vertical=payload.vertical,
        language=payload.language,
        font_size=payload.font_size,
        text=text,
        translation=payload.translation,
    )
    return PageBox(
        box=new_box,
        origin=pagebox.origin,
        payload=fresh,
        edited=pagebox.edited,
        bubble_no=pagebox.bubble_no,
        manual_override=pagebox.manual_override,
        # Phase 8 field policy (RESEARCH §6.5 option b): the override is user
        # intent and cheap to carry; style is carried too (closing the live
        # Phase 7 latent drop); mask/std_dev/fill_color are DELIBERATELY
        # invalidated — a rotated std-dev/border relation is stale, the refit
        # happens on the next fit trigger (08.1: fill_color invalidated alongside).
        inpaint_override=pagebox.inpaint_override,
        style=pagebox.style,
        mask=None,
        std_dev=None,
        fill_color=None,
    )


def rotate_page(
    image_rgb: np.ndarray, mask_bin: np.ndarray, k: int
) -> tuple[np.ndarray, np.ndarray]:
    """Rotate the page image + binary mask by 90°*k — pixel-exact (D-18).

    ``np.rot90`` with the ONE convention (k=-1 CW, 1 CCW, 2 180) on BOTH the
    image and the mask keeps them in the same coordinate frame; the trailing
    ``.copy()`` detaches the results from numpy's rotated views (Pitfall 2).
    Validates ``(H,W,3)`` uint8 / ``(H,W)`` uint8 before the op.
    """
    _validate_image_mask(image_rgb, mask_bin)
    return np.rot90(image_rgb, k=k).copy(), np.rot90(mask_bin, k=k).copy()


def rotate_boxes(boxes: list[PageBox], w: int, h: int, k: int) -> list[PageBox]:
    """Rotate every box (bbox + line quads) by 90°*k — D-15/D-17.

    ``w``/``h`` are the PRE-rotation image dims; each rotated box's quad math
    uses them (matches ``rotate_page``'s coordinate frame).
    """
    return [transform_box_payload(pb, w, h, k) for pb in boxes]


# ---------------------------------------------------------------------------
# Crop (plan 05-02 Task 2) — D-11 exact slice + D-16 drop/clip policy
# ---------------------------------------------------------------------------


def crop_page(
    image_rgb: np.ndarray, mask_bin: np.ndarray, x: int, y: int, w: int, h: int
) -> tuple[np.ndarray, np.ndarray]:
    """Crop the page to ``(x, y, w, h)`` — an exact slice (D-18, Pitfall 2).

    ``x``/``y`` are the crop origin in pre-crop page coordinates; ``w``/``h``
    the crop size. Validates ``(H,W,3)`` uint8 / ``(H,W)`` uint8 and that the
    crop rect is in-range (ints, x/y >= 0, w/h >= 1, fully inside the page)
    BEFORE slicing; ValueError otherwise (image_io.py:65-72 discipline).
    """
    _validate_image_mask(image_rgb, mask_bin)
    for name, value in (("x", x), ("y", y), ("w", w), ("h", h)):
        if not isinstance(value, int):
            raise ValueError(f"crop {name} must be an int, got {type(value).__name__}")
    h_img, w_img = image_rgb.shape[:2]
    if x < 0 or y < 0 or w < 1 or h < 1:
        raise ValueError("crop rect must satisfy x>=0, y>=0, w>=1, h>=1")
    if x + w > w_img or y + h > h_img:
        raise ValueError("crop rect must lie inside the page (H,W) dims")
    return (
        image_rgb[y : y + h, x : x + w].copy(),
        mask_bin[y : y + h, x : x + w].copy(),
    )


def _clip_quad(quad: list, x: int, y: int, w: int, h: int) -> list | None:
    """Clamp a line quad to the crop rect ``[x, x+w] x [y, y+h]`` (D-16).

    Each point's coordinates are clamped to the rect edges — partially
    outside quads CLIP, their points clamp to the new page boundary. If the
    clamped quad is degenerate (zero width or zero height — the quad lies
    fully outside the rect or only touches its edge), ``None`` is returned
    and the caller drops the quad. Never mutates the input quad.
    """
    x2, y2 = x + w, y + h
    clamped = [[max(x, min(x2, px)), max(y, min(y2, py))] for px, py in quad]
    xs = [p[0] for p in clamped]
    ys = [p[1] for p in clamped]
    if max(xs) == min(xs) or max(ys) == min(ys):
        return None
    return clamped


def _clip_box(pagebox: PageBox, x: int, y: int, w: int, h: int) -> PageBox | None:
    """Clip one box (bbox AND line quads) to the crop rect — D-16.

    The bbox is intersected with the crop rect; a zero-area or empty
    intersection (fully outside, or only touching the edge) returns ``None``
    — the caller DROPS the box and counts it. A kept box gets a fresh
    ``PageBox`` (fresh ``@frozen`` ``Box`` + fresh ``TextBlock`` when a
    payload exists) in POST-crop page coordinates: the bbox and every line
    quad are translated by ``(-x, -y)`` and the quads are clamped to
    ``[0, w] x [0, h]``. Line quads that clip to nothing are removed. The
    input PageBox/payload/lines are NEVER mutated (Pitfall 3). Phase 8 field
    policy (RESEARCH §6.5 option b): ``inpaint_override`` and ``style`` are
    carried; the per-box ``mask``/``std_dev`` are deliberately invalidated
    (``None`` — a cropped std-dev/border relation is stale).
    """
    bx1, by1, bx2, by2 = pagebox.box.as_tuple
    nx1 = max(bx1, x)
    ny1 = max(by1, y)
    nx2 = min(bx2, x + w)
    ny2 = min(by2, y + h)
    if nx2 <= nx1 or ny2 <= ny1:
        return None
    # Post-crop page coordinates: translate the intersection by (-x, -y).
    tx1, ty1, tx2, ty2 = nx1 - x, ny1 - y, nx2 - x, ny2 - y
    new_box = Box(tx1, ty1, tx2, ty2)
    payload = pagebox.payload
    if payload is None:
        return PageBox(
            box=new_box,
            origin=pagebox.origin,
            inpaint_override=pagebox.inpaint_override,
            style=pagebox.style,
            mask=None,
            std_dev=None,
            fill_color=None,
        )
    new_lines = []
    for quad in payload.lines:
        clipped = _clip_quad(quad, x, y, w, h)
        if clipped is None:
            continue
        new_lines.append(
            [[max(0, min(w, px - x)), max(0, min(h, py - y))] for px, py in clipped]
        )
    text = payload.text
    if isinstance(text, list):
        text = list(text)
    fresh = TextBlock(
        xyxy=list(new_box.as_tuple),
        lines=new_lines,
        vertical=payload.vertical,
        language=payload.language,
        font_size=payload.font_size,
        text=text,
        translation=payload.translation,
    )
    return PageBox(
        box=new_box,
        origin=pagebox.origin,
        payload=fresh,
        edited=pagebox.edited,
        bubble_no=pagebox.bubble_no,
        manual_override=pagebox.manual_override,
        # Phase 8 field policy (RESEARCH §6.5 option b): carry override +
        # style, deliberately invalidate mask/std_dev/fill_color (stale after crop).
        inpaint_override=pagebox.inpaint_override,
        style=pagebox.style,
        mask=None,
        std_dev=None,
        fill_color=None,
    )


def crop_boxes(
    boxes: list[PageBox], x: int, y: int, w: int, h: int
) -> tuple[list[PageBox], int]:
    """Apply the D-16 drop/clip policy to every box.

    Returns ``(kept_boxes, dropped_count)`` — ``dropped_count`` is the number
    of fully-outside boxes removed (reported in the status bar by the GUI
    apply path; RESEARCH Pitfall 10).
    """
    kept: list[PageBox] = []
    dropped = 0
    for pb in boxes:
        clipped = _clip_box(pb, x, y, w, h)
        if clipped is None:
            dropped += 1
        else:
            kept.append(clipped)
    return kept, dropped


def crop_page_with_boxes(
    image_rgb: np.ndarray,
    mask_bin: np.ndarray,
    boxes: list[PageBox],
    x: int,
    y: int,
    w: int,
    h: int,
) -> tuple[np.ndarray, np.ndarray, list[PageBox], int]:
    """The one-call crop apply seam for the GUI (plan 05-07): crop the image
    + mask and apply the D-16 drop/clip policy in one call.

    Returns ``(image_c, mask_c, kept_boxes, dropped_count)``.
    """
    img_c, msk_c = crop_page(image_rgb, mask_bin, x, y, w, h)
    kept, dropped = crop_boxes(boxes, x, y, w, h)
    return img_c, msk_c, kept, dropped


# ---------------------------------------------------------------------------
# Resize (plan 05-02 Task 3) — D-13 dialog range, A8 LANCZOS/NEAREST, D-18
# ---------------------------------------------------------------------------

# Resize dimension bounds (UI-SPEC surface 26: Resize ranges 1..100000).
MIN_RESIZE_DIM = 1
MAX_RESIZE_DIM = 100000


def resize_page(
    image_rgb: np.ndarray, mask_bin: np.ndarray, new_w: int, new_h: int
) -> tuple[np.ndarray, np.ndarray]:
    """Resize the page: image LANCZOS, mask NEAREST — no soft alpha drift
    (D-18, A8). The binary mask stays strictly 0/255 — never interpolated
    grays. Validates ``(H,W,3)``/``(H,W)`` and ``new_w``/``new_h`` ints in
    ``[1, 100000]`` (UI-SPEC surface 26) before any PIL work (T-05-06).
    """
    _validate_image_mask(image_rgb, mask_bin)
    for name, value in (("new_w", new_w), ("new_h", new_h)):
        if not isinstance(value, int):
            raise ValueError(f"resize {name} must be an int, got {type(value).__name__}")
        if not MIN_RESIZE_DIM <= value <= MAX_RESIZE_DIM:
            raise ValueError(
                f"resize {name} must be within [{MIN_RESIZE_DIM}, {MAX_RESIZE_DIM}]"
            )
    img = np.asarray(
        Image.fromarray(image_rgb, "RGB").resize(
            (new_w, new_h), Image.Resampling.LANCZOS
        )
    ).copy()
    msk = np.asarray(
        Image.fromarray(mask_bin, "L").resize(
            (new_w, new_h), Image.Resampling.NEAREST
        )
    ).copy()
    return img, msk


def resize_boxes(
    boxes: list[PageBox], w: int, h: int, new_w: int, new_h: int
) -> list[PageBox]:
    """Scale every box (bbox + line quads) to the new page dims — D-15/D-17.

    Scale factors ``(new_w/w, new_h/h)``; every coordinate is rounded via
    ``int(round(coord * scale))`` (Pitfall 6 int discipline) and the bbox is
    re-normalized. ``w``/``h`` are the PRE-resize image dims. Fresh
    ``PageBox``/``TextBlock`` per box — inputs never mutated (Pitfall 3).
    """
    if not isinstance(w, int) or not isinstance(h, int) or w < 1 or h < 1:
        raise ValueError("resize pre-dims w/h must be positive ints")
    sx = new_w / w
    sy = new_h / h

    def _scale_point(px: int, py: int) -> tuple[int, int]:
        return int(round(px * sx)), int(round(py * sy))

    out: list[PageBox] = []
    for pb in boxes:
        x1, y1, x2, y2 = pb.box.as_tuple
        nx1, ny1 = _scale_point(x1, y1)
        nx2, ny2 = _scale_point(x2, y2)
        new_box = Box(min(nx1, nx2), min(ny1, ny2), max(nx1, nx2), max(ny1, ny2))
        payload = pb.payload
        if payload is None:
            out.append(
                PageBox(
                    box=new_box,
                    origin=pb.origin,
                    inpaint_override=pb.inpaint_override,
                    style=pb.style,
                    mask=None,
                    std_dev=None,
                    fill_color=None,
                )
            )
            continue
        new_lines = [
            [list(_scale_point(px, py)) for px, py in quad] for quad in payload.lines
        ]
        text = payload.text
        if isinstance(text, list):
            text = list(text)
        fresh = TextBlock(
            xyxy=list(new_box.as_tuple),
            lines=new_lines,
            vertical=payload.vertical,
            language=payload.language,
            font_size=payload.font_size,
            text=text,
            translation=payload.translation,
        )
        out.append(
            PageBox(
                box=new_box,
                origin=pb.origin,
                payload=fresh,
                edited=pb.edited,
                bubble_no=pb.bubble_no,
                manual_override=pb.manual_override,
                # Phase 8 field policy (RESEARCH §6.5 option b): carry
                # override + style, deliberately invalidate mask/std_dev/fill_color
                # (stale after resize).
                inpaint_override=pb.inpaint_override,
                style=pb.style,
                mask=None,
                std_dev=None,
                fill_color=None,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Levels (plan 05-02 Task 3) — D-12 numpy LUT, geometry-free (D-15)
# ---------------------------------------------------------------------------


def levels_lut(black: int, white: int, gamma: float) -> np.ndarray:
    """Build the 256-entry uint8 levels lookup table (D-12, RESEARCH Pattern 4).

    ``lut[v]`` maps input value ``v`` to its output: ``(v - black) /
    max(white - black, 1)`` clipped to ``[0, 1]``, gamma-corrected with
    ``**(1/gamma)``, scaled to ``[0, 255]``. 256 entries — NEVER the 768-entry
    PIL ``point()`` form (Pitfall 1; the numpy path is byte-identical and
    simpler). The white>black clamp (T-05-07, UI-SPEC surface 25): the range
    is internally normalized to ``[min(black, white), max(black, white)]`` so
    the LUT is ALWAYS monotone non-decreasing — an inverted map can never
    render, even when ``white <= black``. ``gamma`` must be > 0.
    """
    if not isinstance(gamma, (int, float)) or gamma <= 0:
        raise ValueError("gamma must be a positive number")
    lo = min(black, white)
    hi = max(black, white)
    lut = np.arange(256, dtype=np.float64)
    lut = (lut - lo) / max(hi - lo, 1)
    lut = np.clip(lut, 0.0, 1.0) ** (1.0 / gamma)
    return (lut * 255.0).round().astype(np.uint8)


def levels_page(
    image_rgb: np.ndarray, black: int, white: int, gamma: float
) -> np.ndarray:
    """Apply levels to the page pixels — geometry-free by design (D-15).

    Only the image is touched: the mask and boxes are NOT arguments and NOT
    transformed (a levels edit is pixels-only). ``levels_lut(...)[image_rgb]``
    is a fancy-index per-channel LUT apply (RESEARCH Pattern 4); the trailing
    ``.copy()`` detaches the result (Pitfall 2). Validates ``(H,W,3)`` uint8.
    """
    # levels is image-only: validate the image shape without a mask argument.
    if (
        image_rgb.ndim != 3
        or image_rgb.shape[2] != 3
        or image_rgb.dtype != np.uint8
    ):
        raise ValueError("expected (H,W,3) uint8 RGB")
    return levels_lut(black, white, gamma)[image_rgb].copy()


# ---------------------------------------------------------------------------
# Curves (plan 06-01, PROJ-04 "curves" half) — D-04/D-06 curve LUT math
# ---------------------------------------------------------------------------


def curve_lut(points: list[tuple[int, int]]) -> np.ndarray:
    """Build a 256-entry uint8 curve lookup table (D-04/D-06, PROJ-04 curves).

    ``lut[v]`` maps input value ``v`` to the piecewise-linear interpolation
    of the control points (Photoshop convention). Backstop (T-05-07
    discipline, the same guarantee ``levels_lut`` documents): the points are
    sorted by x, duplicate x kept LAST-WINS, x and y clipped to [0,255], and
    the (0,0)/(255,255) endpoints default in when absent — a degenerate point
    set can never produce NaN, an out-of-range index, or a silently-wrong
    map; interior non-monotone shapes remain legal (D-04 allows them).
    Returns a detached uint8 array.
    """
    clipped = [
        (max(0, min(255, int(x))), max(0, min(255, int(y)))) for x, y in points
    ]
    last_wins: dict[int, int] = {}
    for x, y in sorted(clipped, key=lambda p: p[0]):
        last_wins[x] = y
    xs = list(last_wins.keys())
    ys = [last_wins[x] for x in xs]
    if not xs or xs[0] != 0:
        xs.insert(0, 0)
        ys.insert(0, 0)
    if xs[-1] != 255:
        xs.append(255)
        ys.append(255)
    lut = np.interp(np.arange(256), xs, ys)
    return np.clip(np.round(lut), 0, 255).astype(np.uint8)


def curves_page(
    image_rgb: np.ndarray,
    master_points: list[tuple[int, int]],
    channel_points: dict[str, list[tuple[int, int]]],
) -> np.ndarray:
    """Apply master + per-channel curves to the page pixels — geometry-free
    by design (D-15): only the image is touched, mask and boxes are NOT
    arguments. Composition (A1, PROJ-04): the master LUT applies to ALL
    channels first, then each per-channel LUT applies to its plane AFTER the
    master (``out_c = channel_lut_c[master_lut[v]]``). Validates (H,W,3)
    uint8 (ValueError otherwise, the ``levels_page`` message); the trailing
    ``.copy()`` detaches the result (Pitfall 2).
    """
    if (
        image_rgb.ndim != 3
        or image_rgb.shape[2] != 3
        or image_rgb.dtype != np.uint8
    ):
        raise ValueError("expected (H,W,3) uint8 RGB")
    master = curve_lut(master_points)
    out = master[image_rgb]
    for ch, idx in (("R", 0), ("G", 1), ("B", 2)):
        pts = channel_points.get(ch)
        if pts:
            out[..., idx] = curve_lut(pts)[out[..., idx]]
    return out.copy()


# ---------------------------------------------------------------------------
# Level picks (quick-261102-ifg) — percentile Auto + the patch median sampler
# ---------------------------------------------------------------------------


def auto_levels_points(hist, clip: float = 0.005) -> tuple[int, int]:
    """Derive ``(black, white)`` input-level points from a 256-bin histogram.

    The percentile-clip Auto of the scanlation levelers: ``clip`` is the
    per-end fraction of total mass discarded before each point (Adobe's
    Levels default 0.5% — GIMP uses 0.6% — chosen here). ``hist`` is any
    numeric 256-bin array (the dialog passes its precomputed D-08 float64
    luminance histogram). ``total == 0`` returns the identity ``(0, 255)``
    — a null histogram must level nothing, and must never divide by zero.

    Otherwise ``cdf = np.cumsum(hist)`` and each point is the FIRST bin
    whose cumulative mass reaches the threshold — the nearest-bin-above
    form ``np.searchsorted(cdf, clip * total)`` /
    ``np.searchsorted(cdf, (1.0 - clip) * total)``. Guards:
    ``black = min(black, 254)`` and
    ``white = min(max(white, black + 1), 255)`` — ``white >= black + 1``
    ALWAYS holds, so a single spike at 255 degenerates to ``(254, 255)``
    and a single mid spike to ``(v, v + 1)`` (both legal monotone maps).
    Pure function: ``hist`` is read, never mutated.
    """
    arr = np.asarray(hist, dtype=np.float64)
    total = float(arr.sum())
    if total == 0.0:
        return (0, 255)
    cdf = np.cumsum(arr)
    black = int(np.searchsorted(cdf, clip * total))
    white = int(np.searchsorted(cdf, (1.0 - clip) * total))
    black = min(black, 254)
    white = min(max(white, black + 1), 255)
    return (black, white)


def patch_level(
    page_rgb: np.ndarray,
    x: int,
    y: int,
    radius: int = 2,
    channel: str = "luminance",
) -> int:
    """The picked white/black point value: MEDIAN luminance over the patch.

    The eyedropper statistic for the Curves level picker (quick-261102-ifg):
    the odd square of side ``2*radius + 1`` in FULL-RESOLUTION IMAGE pixels
    around ``(x, y)``, edge-clipped at the page bounds — ``page[max(0,
    y-r):min(H, y+r+1), max(0, x-r):min(W, x+r+1)]`` — so a corner click
    still reads a valid 3x3. Luminance uses the SAME 0.299/0.587/0.114
    float64 weights as the Curves dialog's histogram (pick values live in
    the curve's x-space). The statistic is the MEDIAN — a DELIBERATE
    deviation from the canonical GIMP/darktable MEAN (the median is robust
    to JPEG halos and dust specks around the click; the deviation is the
    feature, not an accident). Returns ``int(round(median))`` clamped to
    ``[0, 255]``.

    quick-261104-nar: the additive ``channel`` kwarg ("luminance" default /
    "R" / "G" / "B") lets a gray-mode dropper sample the PLANE the user is
    grading — "R"/"G"/"B" take the median of that plane over the same
    edge-clipped patch instead of the weighted luminance. An invalid
    channel raises ValueError (fail loudly — programming error).

    Caller (261102-ifg amendment 2): the Curves dropper overlay maps the
    screen click back to a FULL-RES page pixel on the ORIGINAL pre-Curves
    image (main_window ``_on_curves`` sampler), so this reads true
    original values regardless of canvas zoom/pan.

    ``x`` is the COLUMN, ``y`` is the ROW. Validates ``(H, W, 3)`` uint8
    (the ``levels_page`` ValueError message) and ``0 <= x < W``,
    ``0 <= y < H`` — the caller's mapping already bounds-checks, so an
    out-of-bounds call is a programming error that must fail loudly. The
    page is never mutated.
    """
    if (
        page_rgb.ndim != 3
        or page_rgb.shape[2] != 3
        or page_rgb.dtype != np.uint8
    ):
        raise ValueError("expected (H,W,3) uint8 RGB")
    if channel not in ("luminance", "R", "G", "B"):
        raise ValueError(
            f"channel must be 'luminance', 'R', 'G' or 'B', got {channel!r}"
        )
    h_img, w_img = page_rgb.shape[:2]
    if not 0 <= x < w_img:
        raise ValueError(f"x must be a column index in [0, {w_img - 1}], got {x}")
    if not 0 <= y < h_img:
        raise ValueError(f"y must be a row index in [0, {h_img - 1}], got {y}")
    r = int(radius)
    patch = page_rgb[
        max(0, y - r) : min(h_img, y + r + 1),
        max(0, x - r) : min(w_img, x + r + 1),
    ]
    if channel == "luminance":
        vals = (
            0.299 * patch[..., 0].astype(np.float64)
            + 0.587 * patch[..., 1].astype(np.float64)
            + 0.114 * patch[..., 2].astype(np.float64)
        )
    else:
        vals = patch[..., ("R", "G", "B").index(channel)].astype(np.float64)
    return int(min(255, max(0, round(float(np.median(vals))))))


# ---------------------------------------------------------------------------
# Grayscale prep + color-page heuristic (quick-261104-nar) — batch leveling
# ---------------------------------------------------------------------------

# The is_likely_color threshold (locked D-2): the mean per-pixel channel
# spread above which a page is treated as color. 12.0 keeps gray scans with
# ±5 per-channel noise safely under while saturated covers/inserts sit well
# above; a named, boundary-tested constant so tuning never touches call
# sites.
COLOR_SPREAD_THRESHOLD = 12.0

# The legal to_grayscale modes (locked D-3): the dialog's luminance weights
# or one verbatim plane (the stain-buster — extracting one channel removes
# coffee/heat stains on recycled paper).
_GRAY_MODES = ("luminance", "R", "G", "B")


def to_grayscale(page_rgb: np.ndarray, mode: str = "luminance") -> np.ndarray:
    """Convert a page to 8-bit grayscale stored in the (H,W,3) RGB shape.

    NEVER a 1-bit conversion (locked D-3 — "will damage the detail"):
    the result is the SAME (H,W,3) uint8 shape with the 8-bit gray plane
    broadcast to all three channels, so it flows through every existing
    RGB-path op (curves, histogram, display) unchanged. ``mode``:

    - ``"luminance"`` — the dialog's EXACT float64 weights
      ``0.299*R + 0.587*G + 0.114*B`` (the Curves histogram block's
      math — pick values and gray pixels must live in one value-space);
    - ``"R"`` / ``"G"`` / ``"B"`` — that plane verbatim (the stain-buster:
      a single channel often survives a stain the composite does not).

    Pure function: validates (H,W,3) uint8 (the ``levels_page`` ValueError
    message) and ``mode`` membership, never mutates the input, and returns
    a FRESH detached array (Pitfall 2).
    """
    if (
        page_rgb.ndim != 3
        or page_rgb.shape[2] != 3
        or page_rgb.dtype != np.uint8
    ):
        raise ValueError("expected (H,W,3) uint8 RGB")
    if mode not in _GRAY_MODES:
        raise ValueError(f"mode must be one of {_GRAY_MODES}, got {mode!r}")
    if mode == "luminance":
        gray = (
            0.299 * page_rgb[..., 0].astype(np.float64)
            + 0.587 * page_rgb[..., 1].astype(np.float64)
            + 0.114 * page_rgb[..., 2].astype(np.float64)
        )
    else:
        gray = page_rgb[..., ("R", "G", "B").index(mode)].astype(np.float64)
    plane = np.round(gray).clip(0, 255).astype(np.uint8)
    out = np.empty(page_rgb.shape, dtype=np.uint8)
    out[..., 0] = plane
    out[..., 1] = plane
    out[..., 2] = plane
    return out


def is_likely_color(
    page_rgb: np.ndarray, threshold: float = COLOR_SPREAD_THRESHOLD
) -> bool:
    """The cheap color-page heuristic (locked D-2): True when the MEAN
    per-pixel channel spread ``max(R,G,B) - min(R,G,B)`` sits STRICTLY
    above ``threshold`` (a page exactly at the threshold is not color).

    A gray scan (spread ~0, ±5 noise keeps the mean far under 12.0) reads
    False; saturated covers/inserts read True. Pure + fully vectorized —
    no subsampling (a 35MP page is milliseconds). Validates the page
    (the ``levels_page`` ValueError message); the input is never mutated.
    """
    if (
        page_rgb.ndim != 3
        or page_rgb.shape[2] != 3
        or page_rgb.dtype != np.uint8
    ):
        raise ValueError("expected (H,W,3) uint8 RGB")
    spread = (
        page_rgb.max(axis=2).astype(np.float64)
        - page_rgb.min(axis=2).astype(np.float64)
    )
    return bool(float(spread.mean()) > float(threshold))


# ---------------------------------------------------------------------------
# Denoise (quick-260927-gde) — fastNlMeans via the vendored panelcleaner ops
# ---------------------------------------------------------------------------

# Search-window-sized crop border ring excluded by the interior-match test:
# fastNlMeans' border windows truncate against a crop edge (Pitfall 6), so
# pixels within ~search_window_size of the denoised crop's edge carry
# different neighborhood statistics than a whole-image run. The >=
# search_window padding on the region crop confines that divergence to this
# ring; the mask core beyond it is byte-exact.
_DENOISE_BORDER_GUARD = 15


def _denoise_entry(image_rgb: np.ndarray) -> np.ndarray:
    """Normalize any page-like array to a contiguous uint8 (H, W, 3) entry.

    cv2's fastNlMeans raises on float32/float64 input (Pitfall 1); PIL
    round-trips prefer contiguous buffers. Accepts float pages in [0, 255]
    (rounding on the cast, matching PIL's fromarray clamp semantics closely
    enough for a denoise op). Raises ValueError on anything that is not
    (H, W, 3).
    """
    arr = np.asarray(image_rgb)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("expected (H,W,3) RGB page")
    return np.ascontiguousarray(arr, dtype=np.uint8)


def _page_is_grayscale(arr: np.ndarray) -> bool:
    """True when the page's channel spread is <= 1 everywhere — the
    grayscale auto-dispatch condition (RESEARCH §1/§3): such a page carries
    no chroma, so the single-plane "L" denoise + restack is byte-faithful
    AND ~2-5x faster than the 3-plane variant."""
    return bool(
        np.max(
            np.maximum(
                np.abs(arr[..., 0].astype(np.int16) - arr[..., 1].astype(np.int16)),
                np.maximum(
                    np.abs(arr[..., 0].astype(np.int16) - arr[..., 2].astype(np.int16)),
                    np.abs(arr[..., 1].astype(np.int16) - arr[..., 2].astype(np.int16)),
                ),
            )
        )
        <= 1
    )


def denoise_page(
    image_rgb: np.ndarray,
    strength: int,
    color_filter_strength: int | None = None,
    template_window_size: int = 7,
    search_window_size: int = 21,
) -> np.ndarray:
    """Whole-image fastNlMeans denoise — the global Denoise tool's math
    (quick-260927-gde D-3/D-4).

    POSITIONAL CONTRACT: the signature is exactly ``(image_rgb, strength,
    color_filter_strength=None, template_window_size=7,
    search_window_size=21)`` — the GUI splats
    ``denoise_page(base, *dialog.result_values)`` where ``result_values =
    (strength, color_strength, template_window, search_window)``.

    ``color_filter_strength=None`` (the default) keeps the upstream h =
    h_color = strength coupling; an explicit value denoises chroma
    independently on the colored path (grayscale pages have no chroma — the
    parameter is unused there). Grayscale pages (max channel delta <= 1)
    auto-dispatch to the vendored single-plane denoise and restack to
    (H, W, 3) (the canvas contract — Pitfall 3); anything else takes the
    color-preserving CIELAB variant. NO BGR flip anywhere (Pitfall 2). All
    cv2 work is delegated to ``panelcleaner.image_ops.denoise``. Returns a
    NEW array; the input is never mutated (Pitfall 2). ``strength == 0``
    short-circuits to an unchanged ``.copy()``.
    """
    arr = _denoise_entry(image_rgb)
    strength = max(0, int(strength))
    if strength == 0:
        return arr.copy()

    h_img, w_img = arr.shape[:2]
    if _page_is_grayscale(arr):
        pil_l = Image.fromarray(arr[..., 0], "L")
        denoised = _pc_image_ops.denoise(
            pil_l,
            False,
            strength,
            strength,
            template_window_size,
            search_window_size,
        )
        plane = np.asarray(denoised, dtype=np.uint8)
        return np.ascontiguousarray(np.stack([plane, plane, plane], axis=-1))
    color_h = strength if color_filter_strength is None else int(color_filter_strength)
    denoised = _pc_image_ops.denoise(
        Image.fromarray(arr, "RGB"),
        True,
        strength,
        color_h,
        template_window_size,
        search_window_size,
    )
    out = np.asarray(denoised, dtype=np.uint8)
    # m-2 (260927-gde review): the canvas (H, W, 3) contract is a runtime
    # guarantee, not a debug aid — assert is stripped under -O, so raise.
    # (dtype is already pinned at entry by _denoise_entry + the cast above.)
    if out.shape != (h_img, w_img, 3):
        raise ValueError(
            f"denoise returned wrong canvas shape: {out.shape}"
            f" != {(h_img, w_img, 3)}"
        )
    return np.ascontiguousarray(out)


def denoise_inpaint_region(
    image_rgb: np.ndarray,
    inpaint_binary: np.ndarray,
    filter_strength: int = 10,
    color_filter_strength: int = 10,
    colored_images: bool = False,
    outline_size: int = 5,
    fade_radius: int = 1,
    template_window_size: int = 7,
    search_window_size: int = 21,
) -> tuple[np.ndarray, tuple[int, int, int, int] | None]:
    """Denoise ONLY the just-inpainted regions of a page (quick-260927-gde
    D-1): grow the composite inpaint binary by ``outline_size``, fade its
    edges by ``fade_radius`` (the faded "L" mask IS the blend — never
    binarized, Pitfall 7), denoise the >= search_window-padded crop (Pitfall
    6 — border windows truncate otherwise), and paste back through the
    float alpha. The adapted upstream ``denoise_page`` flow (RESEARCH §4)
    with every cv2 step delegated to ``panelcleaner.image_ops``.

    Empty-mask guard: an all-zero ``inpaint_binary`` returns
    ``(arr.copy(), None)`` — fill-only / no-LaMa runs are byte-identical
    no-ops (Pitfall 11). Inputs are NEVER mutated (the worker/result
    boundary); the caller receives a fresh page array plus the denoised
    region's ``(x, y, w, h)`` bbox (or ``None`` for the no-op).
    """
    arr = _denoise_entry(image_rgb)
    mask = np.ascontiguousarray(inpaint_binary, dtype=np.uint8)
    if mask.ndim != 2 or mask.shape != arr.shape[:2]:
        raise ValueError("inpaint_binary must be (H, W) matching the page")
    if not bool(np.any(mask)):
        return arr.copy(), None

    filter_strength = max(0, int(filter_strength))
    if filter_strength == 0:
        return arr.copy(), None

    h_img, w_img = arr.shape[:2]

    # Grow + fade — the faded "L" mask is the float blend, never binarized.
    grown = _pc_image_ops.grow_mask(Image.fromarray(mask, "L"), int(outline_size))
    alpha = np.asarray(_pc_image_ops.fade_mask_edges(grown, int(fade_radius)), dtype=np.uint8)

    # Region bbox from the faded alpha, padded by the search window and
    # clipped to the page (Pitfall 6). Computed HERE — compute_mask_bbox
    # lives in the GUI file and is deliberately not imported (core purity).
    ys, xs = np.nonzero(alpha > 0)
    y1, y2 = int(ys.min()), int(ys.max()) + 1
    x1, x2 = int(xs.min()), int(xs.max()) + 1
    pad = max(0, int(search_window_size))
    cy1 = max(0, y1 - pad)
    cy2 = min(h_img, y2 + pad)
    cx1 = max(0, x1 - pad)
    cx2 = min(w_img, x2 + pad)

    crop = arr[cy1:cy2, cx1:cx2]
    if _page_is_grayscale(arr):
        # Grayscale pages carry no chroma: the single-plane "L" denoise +
        # restack (the ~2-5x fast path, RESEARCH §1/§3). The colored=False
        # 3-plane call cv2 runs otherwise produces a DIFFERENT kernel
        # aggregation than the 1-plane one, so this dispatch must match
        # denoise_page's to keep the region and whole-image results
        # consistent (the interior-match pin depends on it).
        pil_l = Image.fromarray(crop[..., 0], "L")
        den_arr = np.asarray(
            _pc_image_ops.denoise(
                pil_l,
                False,
                filter_strength,
                filter_strength,
                int(template_window_size),
                int(search_window_size),
            ),
            dtype=np.uint8,
        )[..., None]
        den_arr = np.ascontiguousarray(
            np.repeat(den_arr, 3, axis=-1)
        )
    else:
        denoised_crop = _pc_image_ops.denoise(
            Image.fromarray(crop, "RGB"),
            bool(colored_images),
            filter_strength,
            int(color_filter_strength),
            int(template_window_size),
            int(search_window_size),
        )
        den_arr = np.asarray(denoised_crop, dtype=np.uint8)

    # Masked paste-back in float, blended through the faded alpha.
    a = alpha[cy1:cy2, cx1:cx2].astype(np.float64) / 255.0
    blended = np.round(
        den_arr.astype(np.float64) * a[..., None]
        + crop.astype(np.float64) * (1.0 - a[..., None])
    ).astype(np.uint8)

    out = arr.copy()
    out[cy1:cy2, cx1:cx2] = blended
    return out, (int(cx1), int(cy1), int(cx2 - cx1), int(cy2 - cy1))


# ---------------------------------------------------------------------------
# Sharpen (quick-260927-wl2) — edge-masked, thresholded unsharp masking
# ---------------------------------------------------------------------------

# The edge-mask floor band (RESEARCH §1.3): a Scharr magnitude of the BLURRED
# image below `floor` is grain, not edge. Measured on scan-like pages:
# grain-only flat regions peak at ScharrMag p99 ≈ 115 while true ink edges
# reach ≳1400 at p90 — so Gentle(120)/Balanced(80)/Strong(40) separate the
# two populations. The floor is the ONE real knob (exposed via the dialog's
# edge-mask combo); scale + soften stay internal constants.
_SHARPEN_EDGE_FLOORS = (120.0, 80.0, 40.0)  # Gentle / Balanced / Strong
_SHARPEN_MASK_SCALE = 160.0
_SHARPEN_MASK_SOFTEN_SIGMA = 1.0


def sharpen_page(
    image_rgb: np.ndarray,
    amount_pct: int,
    radius_x10: int,
    threshold: int,
    edge_choice: int,
    *,
    stage_cache: dict | None = None,
) -> np.ndarray:
    """Whole-image sharpen — the global Sharpen tool's math (quick-260927-wl2
    D-1, RESEARCH §1.1): edge-masked, thresholded unsharp masking composed
    manually in cv2 (PIL.UnsharpMask cannot express the edge mask, RESEARCH
    §1.2).

    POSITIONAL CONTRACT: the signature is exactly
    ``(image_rgb, amount_pct, radius_x10, threshold, edge_choice)`` — the GUI
    splats ``sharpen_page(base, *dialog.result_values)`` where
    ``result_values = (amount_pct, radius_x10, threshold, edge_choice)``.

    ``stage_cache`` (KEYWORD-ONLY, default None; quick-260929-ur9): when a
    dict is provided, the radius/edge-dependent stages — the Gaussian blur
    ``g`` and the Scharr edge mask ``m`` — are memoized under the key
    ``(radius_x10, edge_choice, plane shape)`` and reused VERBATIM on hit;
    the difference ``d``, the threshold gate, and the compose ALWAYS
    recompute (the gate depends on threshold, the compose on amount). One
    cache dict per base image, owned by the caller for that image's
    lifetime. Cached and uncached outputs are byte-identical STRUCTURALLY:
    the identical expressions compute every stage whether cached or not —
    the cache only skips recomputing deterministic results (same cv2 calls,
    same inputs, same order). The identity short-circuit below stays AHEAD
    of all cache logic: amount 0 / radius 0 never touch or grow the cache.
    Cache use is GUI-thread-only (sharpen preview renders stay synchronous —
    no locks needed).

    Pipeline (float32 intermediates throughout — numpy uint8 arithmetic
    WRAPS, so every compose happens in float and the result is clipped to
    [0, 255] BEFORE the uint8 cast, RESEARCH §5.4):
    ``G = GaussianBlur(I, sigma = radius_x10 / 10)``; ``D = I - G``;
    ``M = clip((ScharrMag(G) - floor) / 160, 0, 1)`` softened by a σ1.0
    blur (the ``fade_mask_edges`` Gaussian-soften precedent); the threshold
    is ImageMagick's all-or-nothing pixel gate ``|D| >= threshold`` at
    integer levels; ``hp = (amount_pct / 100) * M * where(gate, D, 0)``;
    ``out = clip(I + hp, 0, 255)``. Color pages take the LUMA-ONLY path
    (D-2): D, gate, and mask are computed on ``Y = 0.299R + 0.587G + 0.114B``
    and the SAME high-pass is added to all three channels — no chroma
    fringing by construction. Channel-identical pages (max channel delta
    <= 1, ``_page_is_grayscale``) auto-dispatch to the single-plane pipeline
    and restack to (H, W, 3) — the canvas contract.

    Identity short-circuits: ``amount_pct == 0`` (after clamping at 0) or
    ``radius_x10 <= 0`` return an unchanged ``arr.copy()``. The input is
    NEVER mutated; a fresh contiguous uint8 (H, W, 3) array is returned
    (the shape contract raises ValueError otherwise).
    """
    arr = _denoise_entry(image_rgb)
    amount_pct = max(0, int(amount_pct))
    if amount_pct == 0 or int(radius_x10) <= 0:
        return arr.copy()

    h_img, w_img = arr.shape[:2]
    floor = _SHARPEN_EDGE_FLOORS[
        min(max(int(edge_choice), 0), len(_SHARPEN_EDGE_FLOORS) - 1)
    ]
    amount = amount_pct / 100.0
    sigma = int(radius_x10) / 10.0

    def _sharpen_plane(plane_f32: np.ndarray) -> np.ndarray:
        """The locked USM compose on one float32 plane (RESEARCH §1.1).

        quick-260929-ur9: when ``stage_cache`` is provided, the
        radius/edge-dependent stages (g, m) are memoized under
        ``(radius_x10, edge_choice, plane shape)`` and reused verbatim on
        hit; d / gate / compose always recompute — byte-identity is
        structural (the same expressions run whether cached or not).
        """
        key = (int(radius_x10), int(edge_choice), plane_f32.shape)
        cached = stage_cache.get(key) if stage_cache is not None else None
        if cached is not None:
            g, m = cached
        else:
            g = cv2.GaussianBlur(plane_f32, (0, 0), sigmaX=sigma)
            # Edge mask of the BLURRED image: Scharr gradient magnitude
            # (ksize=-1 == the 3x3 Scharr kernel), floored, normalized,
            # softened — grain stays near zero while real edges reach 1.0.
            sx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=-1)
            sy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=-1)
            mag = cv2.magnitude(sx, sy)
            m = np.clip((mag - floor) / _SHARPEN_MASK_SCALE, 0.0, 1.0)
            m = cv2.GaussianBlur(
                m, (0, 0), sigmaX=_SHARPEN_MASK_SOFTEN_SIGMA
            )
            if stage_cache is not None:
                stage_cache[key] = (g, m)
        d = plane_f32 - g
        gate = np.abs(d) >= float(threshold)
        return amount * m * np.where(gate, d, 0.0)

    if _page_is_grayscale(arr):
        plane_f32 = arr[..., 0].astype(np.float32)
        hp = _sharpen_plane(plane_f32)
        out8 = np.clip(plane_f32 + hp, 0.0, 255.0).astype(np.uint8)
        return np.ascontiguousarray(np.stack([out8, out8, out8], axis=-1))

    # Color path is LUMA-ONLY (D-2): the high-pass is derived from the
    # Rec.601 luma and added IDENTICALLY to all three channels — chroma
    # deltas are preserved to the rounding of the shared cast.
    y = (
        0.299 * arr[..., 0].astype(np.float32)
        + 0.587 * arr[..., 1].astype(np.float32)
        + 0.114 * arr[..., 2].astype(np.float32)
    )
    hp = _sharpen_plane(y)
    out = np.clip(arr.astype(np.float32) + hp[..., None], 0.0, 255.0).astype(
        np.uint8
    )
    # m-2 (260927-gde review) discipline: the canvas (H, W, 3) contract is a
    # runtime guarantee, not a debug aid — assert is stripped under -O, raise.
    if out.shape != (h_img, w_img, 3):
        raise ValueError(
            f"sharpen returned wrong canvas shape: {out.shape}"
            f" != {(h_img, w_img, 3)}"
        )
    return np.ascontiguousarray(out)
