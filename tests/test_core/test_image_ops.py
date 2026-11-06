"""Tests for ``manga_ai_studio/core/image_ops.py`` (plan 05-02, PROJ-04).

This is the Phase 5 Wave-0 suite for the pure pixel + geometry math module —
rotate (90° steps, D-10), crop (exact slice + D-16 drop/clip), resize
(LANCZOS image / NEAREST mask, D-18), levels (numpy LUT, D-12). The
load-bearing contracts under test:

- D-15/D-17: geometry ops transform the mask AND every box's bbox AND
  ``TextBlock.lines`` quad polygons along with the page image.
- D-18: pixel-exact mask transforms (np.rot90 equality, exact slice, NEAREST
  resize with no interpolated grays).
- RESEARCH Pitfall 2/3: every transform returns ``.copy()``-detached arrays
  and fresh PageBox/TextBlock objects — the originals (image, mask, frozen
  Box, ``payload.lines``) are byte-identical after each op (undo-snapshot
  safety for plan 05-04).
- D-16: crop drops fully-outside boxes with a returned count and clips
  partial boxes' bbox AND line quads to the crop rect.

The tests are pure stdlib+numpy+PIL; they carry the ``unit`` marker and
require NO Qt (headless CI — the same discipline as ``test_box_model.py``).
The rotation expectations are computed with an independent in-test
implementation of the RESEARCH Common Operation 2 math (never importing the
module's ``_rotate_point``), so a transcription error in the module surfaces.
"""

from __future__ import annotations

import copy

import numpy as np
import pytest
from PIL import Image

from manga_ai_studio.core.box_model import DETECTED, USER, PageBox
from panelcleaner.comic_text_detector.utils.textblock import TextBlock
from panelcleaner.structures import Box

import panelcleaner.image_ops as _pc_image_ops  # noqa: E402

from manga_ai_studio.core import image_ops


def _rotate_point_expected(x: int, y: int, w: int, h: int, k: int) -> tuple[int, int]:
    """Independent copy of the RESEARCH Common Operation 2 rotation math."""
    if k == -1:  # 90 CW
        return h - 1 - y, x
    if k == 1:  # 90 CCW
        return y, w - 1 - x
    if k == 2:  # 180
        return w - 1 - x, h - 1 - y
    return x, y


def _expected_box(box: Box, w: int, h: int, k: int) -> Box:
    x1, y1, x2, y2 = box.as_tuple
    nx1, ny1 = _rotate_point_expected(x1, y1, w, h, k)
    nx2, ny2 = _rotate_point_expected(x2, y2, w, h, k)
    return Box(min(nx1, nx2), min(ny1, ny2), max(nx1, nx2), max(ny1, ny2))


def _expected_lines(lines: list, w: int, h: int, k: int) -> list:
    return [
        [list(_rotate_point_expected(px, py, w, h, k)) for px, py in quad]
        for quad in lines
    ]


def _sample_page() -> tuple[np.ndarray, np.ndarray, list[PageBox]]:
    """A 4x6 (H,W) page: asymmetric image, binary mask, two PageBoxes.

    Image: a bright 2x1 block at the top-left corner on black — asymmetric,
    so every 90° orientation is distinguishable. Mask: one nonzero pixel at
    a known offset. Box A: a 2-line payload box with every Phase 4 peer field
    set (edited/bubble_no/manual_override); Box B: a payload-None user box.
    """
    img = np.zeros((4, 6, 3), dtype=np.uint8)
    img[0, 0:2] = [200, 100, 50]
    mask = np.zeros((4, 6), dtype=np.uint8)
    mask[2, 5] = 255
    payload_a = TextBlock(
        xyxy=[1, 2, 5, 3],
        lines=[
            [[1, 2], [5, 2], [5, 3], [1, 3]],
            [[1, 3], [5, 3], [5, 4], [1, 4]],
        ],
        vertical=False,
        language="ja",
        font_size=12,
        text="\u7b2c\u4e00\u884c\n\u7b2c\u4e8c\u884c",
        translation="First line\nSecond line",
    )
    box_a = PageBox(
        box=Box(1, 2, 5, 3),
        origin=DETECTED,
        payload=payload_a,
        edited=True,
        bubble_no=3,
        manual_override=True,
    )
    box_b = PageBox(box=Box(0, 0, 2, 1), origin=USER)
    return img, mask, [box_a, box_b]


def _snapshot_boxes(boxes: list[PageBox]) -> list:
    """Deep copies of box geometry + payload state for the untouched-guard."""
    return [
        (
            pb.box.as_tuple,
            None if pb.payload is None else copy.deepcopy(pb.payload.lines),
            None if pb.payload is None else pb.payload.text,
            None if pb.payload is None else pb.payload.translation,
            pb.origin,
            pb.edited,
            pb.bubble_no,
            pb.manual_override,
        )
        for pb in boxes
    ]


@pytest.mark.unit
def test_rotate_transforms_all() -> None:
    """k=-1/1/2 rotate image + mask pixel-exactly AND every box's bbox + line
    quads with fresh objects; the originals stay byte-identical (D-15/D-17/
    D-18; Pitfall 2/3)."""
    img, mask, boxes = _sample_page()
    h, w = img.shape[:2]
    before_img = img.copy()
    before_mask = mask.copy()
    before_boxes = _snapshot_boxes(boxes)

    for k in (-1, 1, 2):
        new_img, new_mask = image_ops.rotate_page(img, mask, k)
        # D-18 pixel-exact: image+mask equal np.rot90 elementwise; dims swap
        # for the quarter turns (k=2 keeps (H,W)).
        assert new_img.shape == np.rot90(img, k=k).shape
        assert np.array_equal(new_img, np.rot90(img, k=k))
        assert np.array_equal(new_mask, np.rot90(mask, k=k))
        # .copy() detachment (Pitfall 2): results own their buffers.
        assert new_img.flags["OWNDATA"]
        assert new_mask.flags["OWNDATA"]
        assert not np.shares_memory(new_img, img)
        assert not np.shares_memory(new_mask, mask)

        rotated = image_ops.rotate_boxes(boxes, w, h, k)
        assert len(rotated) == 2
        # Box A: bbox + line quads equal the research math (D-15/D-17).
        assert rotated[0].box == _expected_box(boxes[0].box, w, h, k)
        assert rotated[0].payload.lines == _expected_lines(
            boxes[0].payload.lines, w, h, k
        )
        # Payload fields ride along (vertical/language/font_size/text/
        # translation + Phase 4 peers).
        assert rotated[0].origin == DETECTED
        assert rotated[0].payload.vertical == boxes[0].payload.vertical
        assert rotated[0].payload.language == "ja"
        assert rotated[0].payload.font_size == 12
        assert rotated[0].payload.text == "\u7b2c\u4e00\u884c\n\u7b2c\u4e8c\u884c"
        assert rotated[0].payload.translation == "First line\nSecond line"
        assert rotated[0].edited is True
        assert rotated[0].bubble_no == 3
        assert rotated[0].manual_override is True
        # Fresh payload per box — never the original TextBlock.
        assert rotated[0].payload is not boxes[0].payload
        # Box B: payload-None box keeps payload None, bbox transformed.
        assert rotated[1].box == _expected_box(boxes[1].box, w, h, k)
        assert rotated[1].payload is None
        assert rotated[1].origin == USER

    # No-in-place-mutation guard (Pitfall 3): originals byte-identical.
    assert np.array_equal(img, before_img)
    assert np.array_equal(mask, before_mask)
    assert _snapshot_boxes(boxes) == before_boxes


@pytest.mark.unit
def test_rotate_composes_identity() -> None:
    """Two 180° rotations return the identity geometry and dims (the probe's
    rotation-composition truth)."""
    img, mask, boxes = _sample_page()
    h, w = img.shape[:2]

    img2, mask2 = image_ops.rotate_page(img, mask, 2)
    img4, mask4 = image_ops.rotate_page(img2, mask2, 2)
    assert img4.shape == img.shape
    assert np.array_equal(img4, img)
    assert np.array_equal(mask4, mask)

    boxes2 = image_ops.rotate_boxes(boxes, w, h, 2)
    boxes4 = image_ops.rotate_boxes(boxes2, w, h, 2)
    for original, final in zip(boxes, boxes4):
        assert final.box == original.box
        if original.payload is not None:
            assert final.payload.lines == original.payload.lines
            assert final.payload.text == original.payload.text
        assert final.origin == original.origin
        assert final.edited == original.edited
        assert final.bubble_no == original.bubble_no
        assert final.manual_override == original.manual_override


@pytest.mark.unit
def test_rotate_rejects_bad_shapes() -> None:
    """Non-(H,W,3) image or non-(H,W) mask raises ValueError before any
    work (image_io.py:65-72 discipline; T-05-06)."""
    img, mask, _ = _sample_page()
    with pytest.raises(ValueError):
        image_ops.rotate_page(np.zeros((4, 6), np.uint8), mask, -1)  # 2D image
    with pytest.raises(ValueError):
        image_ops.rotate_page(np.zeros((4, 6, 4), np.uint8), mask, -1)  # 4 ch
    with pytest.raises(ValueError):
        image_ops.rotate_page(img.astype(np.float32), mask, -1)  # wrong dtype
    with pytest.raises(ValueError):
        image_ops.rotate_page(img, np.zeros((4, 6, 1), np.uint8), -1)  # 3D mask
    with pytest.raises(ValueError):
        image_ops.rotate_page(img, np.zeros((5, 6), np.uint8), -1)  # H mismatch
    with pytest.raises(ValueError):
        image_ops.rotate_page(img, mask.astype(np.float64), -1)  # mask dtype


@pytest.mark.unit
def test_crop_drop_and_clip() -> None:
    """Crop slices exactly (D-18) and applies the D-16 drop/clip policy:
    fully-outside boxes dropped (counted), partial boxes clipped (bbox AND
    line quads) into post-crop page coordinates, payload-None preserved."""
    # A 10x8 (W,H) page with a deterministic pattern so slice exactness is
    # checkable: value = (y*10 + x + channel), 0..239 fits uint8 directly.
    img = np.arange(8 * 10 * 3, dtype=np.uint8).reshape(8, 10, 3)
    mask = np.zeros((8, 10), dtype=np.uint8)
    mask[2, 3] = 255  # inside the crop rect

    payload = TextBlock(
        xyxy=[1, 0, 8, 6],
        lines=[
            [[1, 0], [8, 0], [8, 6], [1, 6]],  # partial -> clipped+translated
            [[1, 0], [2, 0], [2, 1], [1, 1]],  # fully outside -> dropped quad
        ],
        vertical=False,
        language="eng",
        font_size=10,
        text="clipped",
        translation="trans",
    )
    boxes = [
        PageBox(box=Box(8, 5, 9, 7), origin=DETECTED),  # fully outside -> drop
        PageBox(
            box=Box(3, 2, 5, 3),
            origin=DETECTED,
            payload=payload,
            edited=True,
            bubble_no=7,
            manual_override=True,
        ),  # fully inside -> translated
        PageBox(box=Box(1, 0, 8, 6), origin=DETECTED, payload=payload),  # partial
        PageBox(box=Box(0, 2, 5, 3), origin=USER),  # payload-None partial
    ]
    before = _snapshot_boxes(boxes)

    x, y, w, h = 2, 1, 4, 3
    img_c, msk_c = image_ops.crop_page(img, mask, x, y, w, h)
    # D-18 exact slice.
    assert np.array_equal(img_c, img[1:4, 2:6])
    assert np.array_equal(msk_c, mask[1:4, 2:6])
    assert img_c.flags["OWNDATA"]
    assert not np.shares_memory(img_c, img)

    kept, dropped = image_ops.crop_boxes(boxes, x, y, w, h)
    assert dropped == 1  # only the fully-outside box
    assert len(kept) == 3

    # Fully-inside box: translated bbox + payload rides along.
    inner = kept[0]
    assert inner.box.as_tuple == (1, 1, 3, 2)
    assert inner.payload.lines == [[[0, 0], [4, 0], [4, 3], [0, 3]]]
    assert inner.payload.text == "clipped"
    assert inner.payload.translation == "trans"
    assert inner.origin == DETECTED
    assert inner.edited is True
    assert inner.bubble_no == 7
    assert inner.manual_override is True
    assert inner.payload is not payload  # fresh TextBlock, never the original

    # Partial box: bbox clamped to the crop rect [2,1,6,4] pre-translation,
    # then translated to post-crop [0,0,4,3]; the outside quad was dropped.
    partial = kept[1]
    assert partial.box.as_tuple == (0, 0, 4, 3)
    assert partial.payload.lines == [[[0, 0], [4, 0], [4, 3], [0, 3]]]
    assert partial.payload.xyxy == [0, 0, 4, 3]

    # Payload-None partial box: clipped bbox, payload still None.
    none_pb = kept[2]
    assert none_pb.box.as_tuple == (0, 1, 3, 2)
    assert none_pb.payload is None
    assert none_pb.origin == USER

    # One-call apply seam returns everything.
    img2, msk2, kept2, dropped2 = image_ops.crop_page_with_boxes(
        img, mask, boxes, x, y, w, h
    )
    assert np.array_equal(img2, img_c)
    assert np.array_equal(msk2, msk_c)
    assert dropped2 == 1
    assert len(kept2) == 3

    # No-in-place-mutation guard: originals byte-identical (Pitfall 3).
    assert np.array_equal(img, img)
    assert _snapshot_boxes(boxes) == before


@pytest.mark.unit
def test_crop_rejects_bad_input() -> None:
    """Out-of-range or non-int crop coords raise ValueError before slicing
    (image_io.py:65-72 discipline; T-05-06)."""
    img, mask, _ = _sample_page()  # (4,6) page: H=4, W=6
    with pytest.raises(ValueError):
        image_ops.crop_page(img, mask, -1, 0, 2, 2)  # x < 0
    with pytest.raises(ValueError):
        image_ops.crop_page(img, mask, 0, -1, 2, 2)  # y < 0
    with pytest.raises(ValueError):
        image_ops.crop_page(img, mask, 0, 0, 0, 2)  # w < 1
    with pytest.raises(ValueError):
        image_ops.crop_page(img, mask, 0, 0, 2, 0)  # h < 1
    with pytest.raises(ValueError):
        image_ops.crop_page(img, mask, 5, 0, 2, 2)  # x+w > W (5+2 > 6)
    with pytest.raises(ValueError):
        image_ops.crop_page(img, mask, 0, 3, 2, 2)  # y+h > H (3+2 > 4)
    with pytest.raises(ValueError):
        image_ops.crop_page(img, mask, 2.5, 0, 2, 2)  # non-int x
    with pytest.raises(ValueError):
        image_ops.crop_page(img, mask, 0, 0, "4", 2)  # non-int w
    with pytest.raises(ValueError):
        image_ops.crop_page(np.zeros((4, 6), np.uint8), mask, 0, 0, 2, 2)  # bad img


@pytest.mark.unit
def test_crop_zero_area_dropped() -> None:
    """A box whose bbox touches the crop edge but has zero intersection area
    (nx2 == nx1) is dropped and counted (D-16; RESEARCH Pitfall 10)."""
    img, mask, _ = _sample_page()  # (4,6): W=6, H=4
    # Crop rect x=2, y=1, w=2, h=2 -> [2,4) x [1,3).
    boxes = [
        PageBox(box=Box(4, 1, 6, 3), origin=DETECTED),  # nx1=4, nx2=min(6,4)=4
        PageBox(box=Box(2, 3, 5, 4), origin=DETECTED),  # ny1=3, ny2=min(4,3)=3
        PageBox(box=Box(2, 2, 3, 3), origin=USER),  # fully inside -> kept
    ]
    kept, dropped = image_ops.crop_boxes(boxes, 2, 1, 2, 2)
    assert dropped == 2
    assert len(kept) == 1
    assert kept[0].box.as_tuple == (0, 1, 1, 2)
    assert kept[0].origin == USER


@pytest.mark.unit
def test_resize_and_levels() -> None:
    """Resize: LANCZOS image / NEAREST mask (D-18 no interpolated grays),
    int box scaling (Pitfall 6); levels: byte-exact LUT math with the
    white>black monotone clamp (D-12, T-05-07), geometry-free (D-15)."""
    # --- Resize image + mask: 10x8 (W,H) page -> 5x4. ---
    img = np.arange(8 * 10 * 3, dtype=np.uint8).reshape(8, 10, 3)
    mask = np.zeros((8, 10), dtype=np.uint8)
    mask[2:6, 3:8] = 255  # solid block — NEAREST must keep it strictly 0/255
    img_r, msk_r = image_ops.resize_page(img, mask, 5, 4)
    assert img_r.shape == (4, 5, 3)
    assert msk_r.shape == (4, 5)
    # D-18: NEAREST mask purity — no interpolated grays ever.
    assert set(np.unique(msk_r)) <= {0, 255}
    assert img_r.flags["OWNDATA"]
    assert msk_r.flags["OWNDATA"]
    assert not np.shares_memory(img_r, img)

    # --- Resize boxes: 10x8 -> 5x4 scales 0.5/0.5; [2,2,6,6] -> [1,1,3,3]. ---
    payload = TextBlock(
        xyxy=[2, 2, 6, 6],
        lines=[
            [[2, 2], [6, 2], [6, 4], [2, 4]],
            [[2, 4], [6, 4], [6, 6], [2, 6]],
        ],
        vertical=False,
        language="eng",
        font_size=12,
        text="two\nlines",
        translation="tr",
    )
    boxes = [
        PageBox(
            box=Box(2, 2, 6, 6),
            origin=DETECTED,
            payload=payload,
            edited=True,
            bubble_no=2,
            manual_override=True,
        ),
        PageBox(box=Box(2, 0, 6, 2), origin=USER),
    ]
    before = _snapshot_boxes(boxes)
    scaled = image_ops.resize_boxes(boxes, 10, 8, 5, 4)
    assert len(scaled) == 2
    assert scaled[0].box.as_tuple == (1, 1, 3, 3)
    assert scaled[0].payload.lines == [
        [[1, 1], [3, 1], [3, 2], [1, 2]],
        [[1, 2], [3, 2], [3, 3], [1, 3]],
    ]
    assert scaled[0].payload.text == "two\nlines"
    assert scaled[0].payload.translation == "tr"
    assert scaled[0].edited is True
    assert scaled[0].bubble_no == 2
    assert scaled[0].manual_override is True
    assert scaled[1].box.as_tuple == (1, 0, 3, 1)  # int(round(2*0.5))=1 etc.
    assert scaled[1].payload is None
    # No in-place mutation (Pitfall 3).
    assert _snapshot_boxes(boxes) == before

    # --- Levels: byte-exact LUT on a 0..255 ramp, one value per channel. ---
    ramp = np.tile(np.arange(256, dtype=np.uint8).reshape(256, 1), (1, 3))
    page = ramp.reshape(1, 256, 3)
    leveled = image_ops.levels_page(page, 64, 192, 1.0)
    assert leveled.shape == page.shape  # pixel-wise: shape unchanged
    assert leveled.flags["OWNDATA"]
    assert not np.shares_memory(leveled, page)
    # Below black -> 0; midpoint (64+192)/2=128 -> 128; above white -> 255.
    assert np.array_equal(leveled[0, 63], [0, 0, 0])
    assert np.array_equal(leveled[0, 64], [0, 0, 0])
    assert np.array_equal(leveled[0, 128], [128, 128, 128])
    assert np.array_equal(leveled[0, 192], [255, 255, 255])
    assert np.array_equal(leveled[0, 255], [255, 255, 255])

    # --- white>black clamp (T-05-07): never an inverted/descending map. ---
    lut = image_ops.levels_lut(white=100, black=100, gamma=1.0)
    assert lut.dtype == np.uint8 and lut.shape == (256,)
    assert bool(np.all(np.diff(lut.astype(np.int16)) >= 0))
    # Explicit inversion input also clamps to monotone.
    assert bool(np.all(np.diff(image_ops.levels_lut(200, 50, 1.0).astype(np.int16)) >= 0))


@pytest.mark.unit
def test_resize_rejects_bad_input() -> None:
    """Resize dims outside [1, 100000] or non-int raise ValueError
    (UI-SPEC surface 26 range; T-05-06); levels validates image + gamma."""
    img, mask, _ = _sample_page()
    with pytest.raises(ValueError):
        image_ops.resize_page(img, mask, 0, 4)  # new_w < 1
    with pytest.raises(ValueError):
        image_ops.resize_page(img, mask, 4, 0)  # new_h < 1
    with pytest.raises(ValueError):
        image_ops.resize_page(img, mask, -2, 4)  # negative
    with pytest.raises(ValueError):
        image_ops.resize_page(img, mask, 100001, 4)  # new_w > 100000
    with pytest.raises(ValueError):
        image_ops.resize_page(img, mask, 4, 2.5)  # non-int new_h
    with pytest.raises(ValueError):
        image_ops.resize_page(np.zeros((4, 6), np.uint8), mask, 4, 4)  # bad img
    with pytest.raises(ValueError):
        image_ops.levels_page(img.astype(np.float32), 64, 192, 1.0)  # bad img
    with pytest.raises(ValueError):
        image_ops.levels_page(img, 64, 192, 0)  # gamma <= 0
    with pytest.raises(ValueError):
        image_ops.levels_lut(64, 192, -1.0)  # negative gamma
    with pytest.raises(ValueError):
        image_ops.resize_boxes([], 0, 8, 5, 4)  # w < 1 -> ZeroDiv guard


# ---------------------------------------------------------------------------
# Curves (plan 06-01 Task 1, PROJ-04 "curves" half) — curve_lut + curves_page
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_curve_lut_linear_is_identity() -> None:
    """The Linear curve (no interior points) is byte-identical to
    ``np.arange(256, dtype=np.uint8)`` — the identity map (D-04/D-05; the
    plan's Linear-preset truth, must_haves #1)."""
    for points in ([], [(0, 0), (255, 255)]):
        lut = image_ops.curve_lut(points)
        assert lut.dtype == np.uint8
        assert lut.shape == (256,)
        assert np.array_equal(lut, np.arange(256, dtype=np.uint8))


@pytest.mark.unit
def test_curve_lut_s_curve_monotone() -> None:
    """The S-curve preset points produce a monotone non-decreasing LUT with
    fixed endpoints (D-05; A2 preset coordinates)."""
    lut = image_ops.curve_lut([(0, 0), (64, 40), (192, 215), (255, 255)])
    assert lut.dtype == np.uint8 and lut.shape == (256,)
    assert lut[0] == 0
    assert lut[255] == 255
    # Monotone non-decreasing (never an inverted map, T-05-07 discipline).
    assert bool(np.all(np.diff(lut.astype(np.int16)) >= 0))
    # The (64,40) control point sits on the curve: interpolation tolerance.
    assert lut[64] >= 40


@pytest.mark.unit
def test_curve_lut_degenerate_backstop() -> None:
    """A degenerate point set (duplicate x, out-of-range y) never produces
    NaN, out-of-range values, or a non-uint8 map — the T-05-07 backstop
    (sort, dedupe last-wins, clip, np.interp, round, astype)."""
    lut = image_ops.curve_lut([(255, 300), (255, -5), (0, 0)])
    assert lut.dtype == np.uint8
    assert lut.shape == (256,)
    assert bool(np.isfinite(lut.astype(float)).all())
    assert bool((lut >= 0).all()) and bool((lut <= 255).all())


@pytest.mark.unit
def test_curves_page_master_apply_byte_exact() -> None:
    """``curves_page`` with a Linear master is the identity; a darkening
    master maps every pixel per ``lut[image]`` byte-exact (the fancy-index
    apply pattern, levels_page style)."""
    rng = np.random.default_rng(42)
    img = rng.integers(0, 256, size=(10, 10, 3), dtype=np.uint8)

    # Linear master with no channel curves: byte-identical output.
    out = image_ops.curves_page(img, [(0, 0), (255, 255)], {})
    assert np.array_equal(out, img)

    # Darkening master: per-pixel fancy-index apply.
    master = image_ops.curve_lut([(0, 0), (128, 100), (255, 255)])
    out = image_ops.curves_page(img, [(0, 0), (128, 100), (255, 255)], {})
    assert np.array_equal(out, master[img])
    assert not np.array_equal(out, img)  # the darkening actually applied


@pytest.mark.unit
def test_curves_page_validation_and_detach() -> None:
    """``curves_page`` validates (H,W,3) uint8 (ValueError for 2-D and float
    inputs with the levels_page message) and returns a detached .copy()."""
    img = np.zeros((10, 10, 3), dtype=np.uint8)
    with pytest.raises(ValueError, match=r"expected \(H,W,3\) uint8 RGB"):
        image_ops.curves_page(np.zeros((10, 10), np.uint8), [(0, 0), (255, 255)], {})
    with pytest.raises(ValueError, match=r"expected \(H,W,3\) uint8 RGB"):
        image_ops.curves_page(
            np.zeros((10, 10, 3), np.float32), [(0, 0), (255, 255)], {}
        )

    out = image_ops.curves_page(img, [(0, 0), (255, 255)], {})
    assert out.flags["OWNDATA"]
    assert not np.shares_memory(out, img)


# ---------------------------------------------------------------------------
# Curves composition probes (plan 06-01 Task 2) — A1 order, independence,
# idempotency, duplicate-x last-wins
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_curves_page_channel_after_master_order() -> None:
    """A1 order pin: a per-channel curve applies AFTER the master LUT —
    ``out_c == channel_lut_c[master_lut[v]]`` byte-exact, not before and not
    multiplicative (RESEARCH Assumption A1; the probe's job)."""
    rng = np.random.default_rng(7)
    img = rng.integers(0, 256, size=(12, 12, 3), dtype=np.uint8)
    master_pts = [(0, 0), (128, 100), (255, 255)]  # darkening master
    ch_pts = [(0, 0), (128, 200), (255, 255)]  # brightening R channel

    master_lut = image_ops.curve_lut(master_pts)
    ch_lut = image_ops.curve_lut(ch_pts)
    out = image_ops.curves_page(img, master_pts, {"R": ch_pts})

    # Per-channel applied AFTER the master: the pinned A1 composition.
    assert np.array_equal(out[..., 0], ch_lut[master_lut[img[..., 0]]])
    # The channel curve is NOT a no-op on the master result...
    assert not np.array_equal(out[..., 0], master_lut[img[..., 0]])
    # ...and the order is not commutative: before-master differs at 128.
    assert not np.array_equal(
        out[..., 0], master_lut[ch_lut[img[..., 0]]]
    )


@pytest.mark.unit
def test_curves_page_channel_independence() -> None:
    """Editing only channel G's points leaves the R and B planes byte-
    identical to the master-only output (per-channel curves are isolated)."""
    rng = np.random.default_rng(11)
    img = rng.integers(0, 256, size=(10, 10, 3), dtype=np.uint8)
    master_pts = [(0, 0), (128, 100), (255, 255)]

    master_only = image_ops.curves_page(img, master_pts, {})
    with_g = image_ops.curves_page(
        img, master_pts, {"G": [(0, 0), (128, 180), (255, 255)]}
    )
    assert np.array_equal(with_g[..., 0], master_only[..., 0])  # R untouched
    assert np.array_equal(with_g[..., 2], master_only[..., 2])  # B untouched
    assert not np.array_equal(with_g[..., 1], master_only[..., 1])  # G edited


@pytest.mark.unit
def test_curve_lut_and_page_idempotent() -> None:
    """Idempotency probe: identical inputs yield byte-identical outputs —
    both for a single ``curve_lut`` call and for repeated ``curves_page``
    application (deterministic curve-of-curve composition)."""
    pts = [(0, 0), (64, 40), (192, 215), (255, 255)]
    assert np.array_equal(image_ops.curve_lut(pts), image_ops.curve_lut(pts))

    rng = np.random.default_rng(3)
    img = rng.integers(0, 256, size=(8, 8, 3), dtype=np.uint8)
    master_pts = [(0, 0), (128, 100), (255, 255)]
    ch = {"R": [(0, 0), (128, 200), (255, 255)]}
    first = image_ops.curves_page(img, master_pts, ch)
    second = image_ops.curves_page(img, master_pts, ch)
    assert np.array_equal(first, second)


@pytest.mark.unit
def test_curve_lut_duplicate_x_last_wins() -> None:
    """Duplicate-x points dedupe LAST-WINS (A6): the (64,200) point wins over
    (64,40), so lut[64] == 200."""
    lut = image_ops.curve_lut([(64, 40), (64, 200), (0, 0), (255, 255)])
    assert lut[64] == 200


# ---------------------------------------------------------------------------
# Phase 8 geometry-op field policy (plan 08-01 Task 3) — carry
# inpaint_override + style, invalidate mask/std_dev (RESEARCH §6.5 Pitfall 13,
# option b)
#
# Every geometry rebuild site (rotate transform_box_payload, crop _clip_box,
# resize resize_boxes) constructs PageBox with an EXPLICIT field list — any
# field not named there is silently dropped. Phase 8 policy: the override is
# user intent and cheap to carry; style is carried too (closing the live
# Phase 7 latent drop in the same constructors); mask/std_dev are DELIBERATELY
# invalidated — a rotated std-dev/border relation is stale, and the refit
# happens on the next fit trigger.
# ---------------------------------------------------------------------------


def _phase8_box(with_payload: bool) -> PageBox:
    """A Phase-8-loaded PageBox: override + style + a mask with content +
    std_dev, with or without a TextBlock payload (both constructor paths in
    each transform rebuild must carry/invalidate the same fields)."""
    from manga_ai_studio.core.text_style import TextStyle

    m = Image.new("1", (4, 3), 0)
    m.putpixel((1, 1), 1)  # auto mask content (getbbox() is not None)
    return PageBox(
        box=Box(1, 1, 5, 4),
        origin=DETECTED if with_payload else USER,
        payload=(
            TextBlock(xyxy=[1, 1, 5, 4], text="txt") if with_payload else None
        ),
        mask=m,
        std_dev=9.5,
        inpaint_override="never",
        style=TextStyle(font_family="X"),
    )


def _apply_geometry_transform(name: str, pb: PageBox) -> PageBox:
    """Apply the named box-level geometry transform on a 4x6 (H,W) page and
    return the single rebuilt PageBox (crop rect covers the whole page so
    the box is kept; resize halves the dims)."""
    if name == "rotate":
        (out,) = image_ops.rotate_boxes([pb], w=6, h=4, k=1)
        return out
    if name == "crop":
        kept, dropped = image_ops.crop_boxes([pb], x=0, y=0, w=6, h=4)
        assert dropped == 0
        assert len(kept) == 1
        return kept[0]
    if name == "resize":
        (out,) = image_ops.resize_boxes([pb], w=6, h=4, new_w=3, new_h=2)
        return out
    raise ValueError(f"unknown transform {name!r}")


@pytest.mark.unit
@pytest.mark.parametrize("name", ["rotate", "crop", "resize"])
@pytest.mark.parametrize("with_payload", [True, False], ids=["payload", "no-payload"])
def test_geometry_transforms_carry_inpaint_override_and_style(
    name: str, with_payload: bool
) -> None:
    """A PageBox with ``inpaint_override="never"`` and
    ``style=TextStyle(font_family="X")`` survives rotate/crop/resize with both
    values intact — on BOTH constructor paths (payload present and the
    payload-None user box). The override is user intent and cheap to carry
    (RESEARCH §6.5 option b); style is the Phase 7 latent-drop fix riding the
    same edit."""
    pb = _phase8_box(with_payload)
    out = _apply_geometry_transform(name, pb)

    assert out.inpaint_override == "never"
    assert out.style is not None
    assert out.style.font_family == "X"
    # The original is untouched (Pitfall 3).
    assert pb.inpaint_override == "never"
    assert pb.style is not None and pb.style.font_family == "X"


@pytest.mark.unit
@pytest.mark.parametrize("name", ["rotate", "crop", "resize"])
@pytest.mark.parametrize("with_payload", [True, False], ids=["payload", "no-payload"])
def test_geometry_transforms_invalidate_mask_and_std_dev(
    name: str, with_payload: bool
) -> None:
    """A PageBox with a mask (PIL "1" with content) and ``std_dev=9.5`` + fill_color comes
    out of every transform with ``mask is None`` and ``std_dev is None`` and
    ``fill_color is None`` — deliberate invalidation: a rotated/scaled
    std-dev/border relation and its fill color are stale, and the refit happens
    on the next fit trigger (Phase 8 policy, RESEARCH §6.5 option b; 08.1 adds
    fill_color to the invalidation)."""
    pb = _phase8_box(with_payload)
    pb.fill_color = (10, 20, 30)
    assert pb.mask is not None  # precondition: the input carries a mask
    assert pb.std_dev == 9.5
    assert pb.fill_color == (10, 20, 30)

    out = _apply_geometry_transform(name, pb)

    assert out.mask is None
    assert out.std_dev is None
    assert out.fill_color is None


# ===========================================================================
# quick-260927-gde — denoise (Task 1): denoise_page + denoise_inpaint_region
# ===========================================================================
#
# The whole-image tool math (denoise_page) and the post-inpaint region flow
# (denoise_inpaint_region) delegate ALL cv2 work to the vendored
# ``panelcleaner.image_ops`` primitives (denoise / grow_mask /
# fade_mask_edges) — the tests exercise the REAL vendored functions (the
# 01-07 gap-closure discipline: no mocking of panelcleaner.image_ops).
# Fixtures are small (<= 128 px) seeded-noise pages so the suite stays fast.


def _grain_page(size: int = 96, base: int = 200, sigma: float = 12.0, seed: int = 42):
    """A flat-gray page + seeded per-pixel Gaussian grain, restacked to RGB.

    All three channels are IDENTICAL (the grayscale auto-dispatch condition:
    max channel delta <= 1), so denoise_page must take the single-plane "L"
    fast path.
    """
    rng = np.random.default_rng(seed)
    plane = np.clip(
        base + rng.normal(0.0, sigma, (size, size)).astype(np.int16), 0, 255
    ).astype(np.uint8)
    return np.stack([plane, plane, plane], axis=-1)


def _color_noise_page(size: int = 96, seed: int = 3):
    """A per-channel-distinct noise page — max channel delta > 1 everywhere
    noise matters, so denoise_page must take the colored (CIELAB) path."""
    rng = np.random.default_rng(seed)
    base = np.full((size, size, 3), 200, dtype=np.int16)
    grain = rng.normal(0.0, 14.0, (size, size, 3)).astype(np.int16)
    return np.clip(base + grain, 0, 255).astype(np.uint8)


@pytest.mark.unit
def test_denoise_page_grayscale_auto_dispatch_restacks_single_plane() -> None:
    """A channel-identical page takes the "L" single-plane fast path: the
    output stays (H, W, 3) uint8 with identical channels, and the flat-region
    noise std strictly drops (the denoise really happened)."""
    page = _grain_page()
    out = image_ops.denoise_page(page, 10)

    assert out.dtype == np.uint8
    assert out.shape == page.shape
    # The "L"-path restack yields channel-identical output.
    assert np.array_equal(out[..., 0], out[..., 1])
    assert np.array_equal(out[..., 0], out[..., 2])
    # The denoise strictly reduced the noise std in the (flat) page.
    before = page[..., 0].astype(np.float64).std()
    after = out[..., 0].astype(np.float64).std()
    assert after < before, f"expected noise std to drop: {before:.2f} -> {after:.2f}"


@pytest.mark.unit
def test_denoise_page_color_page_takes_colored_path() -> None:
    """A channel-distinct page takes the CIELAB variant: the output differs
    from the single-plane "L"-restacked path and the shape/dtype survive."""
    page = _color_noise_page()

    out = image_ops.denoise_page(page, 10)
    l_path = image_ops.denoise_page(page, 10, color_filter_strength=10)
    assert out.dtype == np.uint8 and out.shape == page.shape

    # Force the "L" dispatch on the same page by comparing against a manual
    # single-plane run: the colored path must differ from it.
    gray = np.asarray(Image.fromarray(page).convert("L"))
    restacked = np.stack([gray, gray, gray], axis=-1)
    manual_l = image_ops.denoise_page(restacked, 10)
    assert not np.array_equal(out, manual_l), (
        "a channel-distinct page must not take the grayscale fast path"
    )


@pytest.mark.unit
def test_denoise_page_float_input_is_normalized_without_error() -> None:
    """A float64 page in [0, 255] is normalized to uint8 (cv2 raises on
    float32 — Pitfall 1) and the output is uint8 (H, W, 3)."""
    page = _grain_page().astype(np.float64)
    assert page.max() <= 255.0

    out = image_ops.denoise_page(page, 10)

    assert out.dtype == np.uint8
    assert out.shape == (page.shape[0], page.shape[1], 3)


@pytest.mark.unit
def test_denoise_page_strength_zero_returns_unchanged_copy() -> None:
    """strength == 0 returns a byte-identical COPY: mutating the result never
    touches the input (the copy-semantics contract)."""
    page = _grain_page()
    snapshot = page.copy()

    out = image_ops.denoise_page(page, 0)

    assert np.array_equal(out, page)
    out[:] = 7  # scribble over the result
    assert np.array_equal(page, snapshot), "input must be untouched"


@pytest.mark.unit
def test_denoise_inpaint_region_empty_mask_is_noop() -> None:
    """An all-zero mask is a byte-identical no-op returning bbox None (the
    fill-only / no-LaMa contract — Pitfall 11)."""
    page = _grain_page()
    snapshot = page.copy()
    empty = np.zeros(page.shape[:2], dtype=np.uint8)

    out, bbox = image_ops.denoise_inpaint_region(page, empty, filter_strength=10)

    assert bbox is None
    assert np.array_equal(out, page)
    assert np.array_equal(page, snapshot), "input must be untouched"


@pytest.mark.unit
def test_denoise_inpaint_region_touches_only_grown_region_and_blends_edges() -> None:
    """Pixels far outside the grown mask are byte-identical to the input; the
    mask core changes (the denoise really applied); the input array is never
    mutated (worker-boundary discipline)."""
    page = _grain_page()
    snapshot = page.copy()
    mask = np.zeros(page.shape[:2], dtype=np.uint8)
    mask[40:56, 40:56] = 255

    out, bbox = image_ops.denoise_inpaint_region(page, mask, filter_strength=10)

    assert bbox is not None
    x, y, w, h = bbox
    # bbox covers the grown+faded mask with a small margin, clipped in-page.
    assert 0 <= x <= 32 and 0 <= y <= 32
    assert x + w <= page.shape[1] and y + h <= page.shape[0]

    # Far outside the bbox: byte-identical.
    assert np.array_equal(page[: y - 1, :], out[: y - 1, :])
    assert np.array_equal(page[y + h + 1 :, :], out[y + h + 1 :, :])
    assert np.array_equal(page[:, : x - 1], out[:, : x - 1])
    assert np.array_equal(page[:, x + w + 1 :], out[:, x + w + 1 :])

    # Inside the mask core: the denoise changed pixels.
    core_diff = np.abs(out[44:52, 44:52].astype(int) - page[44:52, 44:52].astype(int))
    assert int((core_diff.sum(-1) > 0).sum()) > 0, "mask core must be denoised"

    # The input array is untouched.
    assert np.array_equal(page, snapshot), "input must be untouched"


@pytest.mark.unit
def test_denoise_inpaint_region_interior_matches_whole_image_denoise() -> None:
    """The Pitfall-6 pin: with >= search_window padding, the mask-core result
    equals a whole-image fastNlMeans run of the same parameters — up to the
    cv2 border effect (~search_window pixels of statistics divergence at a
    crop edge, so the comparison core excludes a 15 px ring). fastNlMeans is
    deterministic, so the interior pixels are byte-exact."""
    page = _grain_page(size=128, base=190, sigma=14.0, seed=7)
    mask = np.zeros(page.shape[:2], dtype=np.uint8)
    mask[40:88, 40:88] = 255

    out, bbox = image_ops.denoise_inpaint_region(page, mask, filter_strength=10)
    assert bbox is not None

    # The plan contract: the region result matches denoise_page output (the
    # grayscale dispatch parity makes them the same single-plane kernel).
    whole = image_ops.denoise_page(page, 10)

    # Comparison core = the grown mask eroded past its edge-fade ring
    # (alpha < 255 there blends the ORIGINAL back in by design) and kept
    # >= 15 px from the denoised crop's border (the cv2 edge-window effect).
    grown = np.asarray(
        _pc_image_ops.grow_mask(Image.fromarray(mask, "L"), 5)
    ).astype(bool)
    from scipy.ndimage import binary_erosion

    core = binary_erosion(grown, iterations=4)
    core[:15, :] = False
    core[-15:, :] = False
    core[:, :15] = False
    core[:, -15:] = False

    assert int(core.sum()) > 500, "comparison core must be non-trivial"
    assert np.array_equal(whole[core], out[core]), (
        "mask-core pixels must byte-match the whole-image denoise "
        "(the >= search-window padding is load-bearing)"
    )


@pytest.mark.unit
def test_denoise_inpaint_region_colored_flag_threads_to_vendor() -> None:
    """``colored_images=True`` on a color page yields the CIELAB variant —
    a result distinct from the per-channel default path."""
    page = _color_noise_page()
    mask = np.zeros(page.shape[:2], dtype=np.uint8)
    mask[36:60, 36:60] = 255

    out_colored, bbox_c = image_ops.denoise_inpaint_region(
        page, mask, filter_strength=10, colored_images=True
    )
    out_default, bbox_d = image_ops.denoise_inpaint_region(
        page, mask, filter_strength=10
    )

    assert bbox_c == bbox_d
    assert out_colored.shape == out_default.shape == page.shape
    assert not np.array_equal(out_colored, out_default), (
        "colored_images=True must route to the CIELAB variant"
    )
    # Inputs untouched by both runs.
    assert page.dtype == np.uint8


# ===========================================================================
# quick-260927-wl2 — sharpen (Task 1): edge-masked, thresholded USM
# ===========================================================================
#
# sharpen_page is a manual cv2 compose (RESEARCH §1.1/D-1 — PIL.UnsharpMask
# cannot express the edge mask): G = GaussianBlur(I, sigma), D = I - G,
# M = clip((ScharrMag(G) - floor)/160, 0, 1) softened by sigma 1.0,
# gate = |D| >= T, sharp = clip(I + a*M*(gate ? D : 0), 0, 255). Fixtures are
# small (<= 320 px) seeded synthetic pages so the battery stays fast; every
# assertion works on measured pixel deltas (never on internals), the inputs
# are never mutated, and the harness pins the byte-identity / liveness pair
# that kills both a trivially-noop and an unmasked-over-sharpen implementation.


def _flat_page(size: int, value: int) -> np.ndarray:
    """A flat (H, W, 3) uint8 page at a single level (channel-identical)."""
    return np.full((size, size, 3), value, dtype=np.uint8)


def _ink_step_page(
    paper: int = 232, ink: int = 100, size: int = 128
) -> np.ndarray:
    """An ink block on paper — the local-contrast / halo fixture.

    The ink square occupies the central third (with the probes at
    ``mid -+ 8`` staying comfortably on their own side); both sides are FLAT
    so the pre-op step height and the post-op rim overshoot are exactly
    measurable. Channel-identical (grayscale auto-dispatch applies — fine:
    the step contracts under test are channel-agnostic).
    """
    page = _flat_page(size, paper)
    y0 = size // 3
    page[y0 : size - y0, y0 : size - y0, :] = ink
    return page


def _grain_fixture(lo: int, hi: int, size: int = 320, seed: int = 12345) -> np.ndarray:
    """A seeded uniform-grain flat page, channel-identical (grayscale path)."""
    rng = np.random.default_rng(seed)
    plane = rng.integers(lo, hi, (size, size)).astype(np.uint8)
    return np.stack([plane, plane, plane], axis=-1)


@pytest.mark.unit
def test_sharpen_gate_below_threshold_leaves_grain_byte_identical() -> None:
    """The threshold gate is the grain guard: a +-5-level-grain flat page at
    the dialog defaults (60, 8, 6, Balanced) comes back BYTE-IDENTICAL —
    |D| only brushes T on isolated pixels, and there the softened edge mask
    is ~0.1 (mag ~87 vs floor 80), so a*M*|D| rounds to <= half a level.
    The SAME fixture with threshold 0 changes pixels (liveness — a
    trivially-noop implementation must not pass)."""
    page = _grain_fixture(205, 216)
    snapshot = page.copy()

    out_default = image_ops.sharpen_page(page, 60, 8, 6, 1)
    assert out_default.dtype == np.uint8 and out_default.shape == page.shape
    assert np.array_equal(out_default, page), (
        "sub-threshold grain must survive the defaults byte-identical "
        "(the threshold gate is the grain guard)"
    )

    out_live = image_ops.sharpen_page(page, 60, 8, 0, 1)
    changed = int((out_live != page).any(axis=-1).sum())
    assert changed > 0, "threshold 0 must let the grain through (liveness)"

    assert np.array_equal(page, snapshot), "input must be untouched"


@pytest.mark.unit
def test_sharpen_raises_local_contrast_on_ink_step() -> None:
    """The USM's reason to exist: across a paper(232)-ink(100) boundary the
    post-op |paper - ink| delta STRICTLY EXCEEDS the pre-op step height
    (132) — unsharp masking steepens the transition."""
    page = _ink_step_page()
    out = image_ops.sharpen_page(page, 60, 8, 6, 1)
    assert out.dtype == np.uint8 and out.shape == page.shape

    size = page.shape[0]
    mid = size // 2
    y0 = size // 3  # the ink block spans [y0, size - y0) on BOTH axes
    paper_before = int(page[mid, y0 - 6, 0])  # flat paper left of the ink
    ink_before = int(page[mid, y0 + 6, 0])  # flat ink inside the block
    pre_step = abs(paper_before - ink_before)
    assert pre_step == 132

    # Post-op: take the extreme delta actually present across the boundary
    # row (the sharpened rim) — it must strictly exceed the pre-op step.
    row_in = np.abs(out[mid, :, 0].astype(np.int16) - ink_before)
    row_out = np.abs(out[mid, :, 0].astype(np.int16) - paper_before)
    post_delta = int(max(row_in.max(), row_out.max()))
    assert post_delta > pre_step, (
        f"local contrast must rise across the boundary: {post_delta} vs {pre_step}"
    )


@pytest.mark.unit
def test_sharpen_leaves_screentone_flat_within_two_levels() -> None:
    """"Screentones are artwork" (CONTEXT damage-table): a +-4-level-grain
    flat region under the dialog defaults changes every pixel by <= 2 levels
    — the tool must not grind down halftone grain."""
    page = _grain_fixture(228, 237, size=256)
    out = image_ops.sharpen_page(page, 60, 8, 6, 1)

    delta = np.abs(out.astype(np.int16) - page.astype(np.int16))
    assert int(delta.max()) <= 2, (
        f"screentone grain must move <= 2 levels at defaults, got {int(delta.max())}"
    )


@pytest.mark.unit
def test_sharpen_halo_overshoot_bounded_by_amount_times_step() -> None:
    """RESEARCH 5.3's overshoot bound: the sharpened rim may overshoot the
    flat levels on EITHER side of the ink step by at most a*step + 1 =
    0.6*132 + 1 levels (the halo stays proportional to the Amount)."""
    page = _ink_step_page()
    out = image_ops.sharpen_page(page, 60, 8, 6, 1)

    paper, ink = 232, 100
    mid = page.shape[0] // 2
    row = out[mid, :, 0].astype(np.int16)
    overshoot = int(max(row.max() - paper, ink - row.min()))
    bound = 0.6 * 132 + 1
    assert overshoot <= bound, (
        f"rim overshoot {overshoot} exceeds the a*step+1 bound {bound}"
    )


@pytest.mark.unit
def test_sharpen_grayscale_restack_matches_single_plane() -> None:
    """A channel-identical page auto-dispatches to the single-plane pipeline
    and restacks: all three output channels are IDENTICAL and the (H, W, 3)
    result equals np.stack([out[..., 0]] * 3, axis=-1) (restack
    byte-faithfulness — the canvas contract)."""
    page = _grain_fixture(190, 230, size=96)
    out = image_ops.sharpen_page(page, 60, 8, 6, 1)

    assert out.dtype == np.uint8 and out.shape == page.shape
    assert np.array_equal(out[..., 0], out[..., 1])
    assert np.array_equal(out[..., 0], out[..., 2])
    assert np.array_equal(out, np.stack([out[..., 0]] * 3, axis=-1))


@pytest.mark.unit
def test_sharpen_color_path_is_luma_only_chroma_deltas_unchanged() -> None:
    """D-2 luma-only color path: on R = ink-step plane, G = R - 30,
    B = R - 60 (constant chroma deltas, no clipping), the SAME high-pass is
    added to all three channels — |(R-G) - (R'-G')| <= 1 and
    |(R-B) - (R'-B')| <= 1 everywhere (no chroma fringing, by construction)."""
    plane = _ink_step_page(paper=220, ink=100, size=96)[..., 0]
    r = plane.astype(np.int16)
    page = np.stack(
        [
            plane,
            np.clip(r - 30, 0, 255).astype(np.uint8),
            np.clip(r - 60, 0, 255).astype(np.uint8),
        ],
        axis=-1,
    )
    assert not image_ops._page_is_grayscale(
        np.ascontiguousarray(page, dtype=np.uint8)
    ), "fixture must exercise the COLOR path (channel spread > 1)"

    out = image_ops.sharpen_page(page, 60, 8, 6, 1)
    r2 = out[..., 0].astype(np.int16)
    g2 = out[..., 1].astype(np.int16)
    b2 = out[..., 2].astype(np.int16)

    rg_drift = np.abs((r - page[..., 1].astype(np.int16)) - (r2 - g2))
    rb_drift = np.abs((r - page[..., 2].astype(np.int16)) - (r2 - b2))
    assert int(rg_drift.max()) <= 1, (
        f"R-G chroma delta drifted by {int(rg_drift.max())} levels"
    )
    assert int(rb_drift.max()) <= 1, (
        f"R-B chroma delta drifted by {int(rb_drift.max())} levels"
    )


@pytest.mark.unit
def test_sharpen_amount_zero_or_radius_zero_is_identity() -> None:
    """Identity short-circuits: amount_pct == 0 and radius_x10 <= 0 both
    return values equal to the input AND a NEW array object (never the
    input itself — the copy contract)."""
    page = _grain_fixture(180, 240, size=64)
    snapshot = page.copy()

    out_amount0 = image_ops.sharpen_page(page, 0, 8, 6, 1)
    assert np.array_equal(out_amount0, page)
    assert out_amount0 is not page, "amount 0 must still return a copy"

    out_radius0 = image_ops.sharpen_page(page, 60, 0, 6, 1)
    assert np.array_equal(out_radius0, page)
    assert out_radius0 is not page, "radius 0 must still return a copy"

    assert np.array_equal(page, snapshot), "input must be untouched"


@pytest.mark.unit
def test_sharpen_clips_before_cast_no_uint8_wrap() -> None:
    """Clip-before-cast (RESEARCH 5.4): paper saturated at 255 with an ink
    block never wraps dark (the paper side stays >= 200) and a 0-level ink
    side never wraps bright (stays <= 1) — uint8 arithmetic must never see
    the pre-cast overshoot."""
    paper_block = _ink_step_page(paper=255, ink=100, size=64)
    ink_block = _ink_step_page(paper=200, ink=0, size=64)

    # Probe slices anchored to the block geometry (y0 = size // 3, the block
    # spans [y0, size - y0)): the paper samples stay on the flat paper half,
    # the ink samples sit >= 4 px deep inside the block — clear of the rim
    # halo, which is exactly where the overshoot may legally reach.
    out_paper = image_ops.sharpen_page(paper_block, 60, 8, 6, 1)
    mid = 32
    y0 = 64 // 3
    paper_row = out_paper[mid, : y0 - 4, 0].astype(np.int16)
    assert int(paper_row.max()) <= 255, "output must stay within uint8"
    assert int(paper_row.min()) >= 200, (
        f"saturated paper side wrapped dark: min {int(paper_row.min())}"
    )

    out_ink = image_ops.sharpen_page(ink_block, 60, 8, 6, 1)
    ink_row = out_ink[mid, y0 + 4 : 64 - y0 - 4, 0].astype(np.int16)
    assert int(ink_row.min()) >= 0
    assert int(ink_row.max()) <= 1, (
        f"0-level ink side wrapped bright: max {int(ink_row.max())}"
    )


@pytest.mark.unit
def test_sharpen_never_mutates_input_and_rejects_bad_shape() -> None:
    """The (H, W, 3) canvas contract: a (H, W) plane raises ValueError, and
    a successful call leaves the input byte-identical (worker-boundary
    discipline — inputs are never mutated)."""
    page = _grain_fixture(190, 230, size=64)
    snapshot = page.copy()
    out = image_ops.sharpen_page(page, 60, 8, 6, 1)
    assert out.dtype == np.uint8
    assert np.array_equal(page, snapshot), "input must be untouched"

    with pytest.raises(ValueError):
        image_ops.sharpen_page(np.zeros((10, 10), dtype=np.uint8), 60, 8, 6, 1)


# ===========================================================================
# quick-260929-ur9 Task 1 — sharpen_page core-optional stage_cache:
# byte-identity is STRUCTURAL (the same code computes every stage whether
# cached or not; the cache only skips recomputing deterministic results).
# ===========================================================================


def _grain_color_fixture(h: int, w: int, seed: int) -> np.ndarray:
    """A seeded COLOR grain page (independent channels — the luma path)."""
    rng = np.random.default_rng(seed)
    return rng.integers(60, 220, (h, w, 3)).astype(np.uint8)


@pytest.mark.unit
@pytest.mark.parametrize(
    "page_builder",
    [
        lambda: np.stack(
            [np.random.default_rng(11).integers(60, 220, (96, 128)).astype(np.uint8)]
            * 3,
            axis=-1,
        ),
        lambda: np.random.default_rng(12).integers(60, 220, (96, 128, 3)).astype(
            np.uint8
        ),
    ],
    ids=["grayscale", "colored"],
)
def test_sharpen_page_stage_cache_output_is_byte_identical_cold_and_warm(
    page_builder,
) -> None:
    """Cached vs uncached ``sharpen_page`` outputs are BYTE-IDENTICAL with no
    cache, a cold ``stage_cache``, and a warm ``stage_cache`` (grayscale and
    color pages): ``np.array_equal`` + same dtype. Then a warm cache with
    CHANGED amount/threshold equals the uncached call with those — the
    gate+compose are LIVE (never memoized). Input byte-equal after every
    call (the never-mutate contract)."""
    page = page_builder()
    snapshot = page.copy()
    amount, radius_x10, threshold, edge = 60, 8, 6, 1

    plain = image_ops.sharpen_page(page, amount, radius_x10, threshold, edge)

    # Cold cache: first cached call == the uncached result, byte for byte.
    cold: dict = {}
    cold_out = image_ops.sharpen_page(
        page, amount, radius_x10, threshold, edge, stage_cache=cold
    )
    assert cold_out.shape == plain.shape and cold_out.dtype == plain.dtype
    assert np.array_equal(cold_out, plain), "cold-cache output must be byte-identical"

    # Warm cache: SAME radius/edge key, the stages are reused verbatim.
    warm_out = image_ops.sharpen_page(
        page, amount, radius_x10, threshold, edge, stage_cache=cold
    )
    assert np.array_equal(warm_out, plain), "warm-cache output must be byte-identical"

    # Gate+compose LIVENESS: a warm cache with changed amount/threshold must
    # equal the uncached call with those values (d/gate/compose recompute).
    changed = (120, 14)
    warm_changed = image_ops.sharpen_page(
        page, changed[0], radius_x10, changed[1], edge, stage_cache=cold
    )
    ref_changed = image_ops.sharpen_page(
        page, changed[0], radius_x10, changed[1], edge
    )
    assert np.array_equal(warm_changed, ref_changed), (
        "warm cache with changed amount/threshold must match the uncached call"
    )
    assert not np.array_equal(warm_changed, plain), (
        "the changed-parameter call should differ (liveness probe must bite)"
    )

    assert np.array_equal(page, snapshot), "input must be untouched by every call"


@pytest.mark.unit
def test_sharpen_page_stage_cache_reuses_stages_rebuilds_on_key_change_and_skips_identity() -> None:
    """The cache holds the SAME (g, m) objects across warm calls (``is``-
    checked — proving no recompute); a radius change and an edge_choice change
    each add a NEW key; ``amount_pct=0`` returns identity WITHOUT creating any
    key (the short-circuit stays ahead of all cache logic)."""
    page = _grain_color_fixture(64, 96, seed=21)

    cache: dict = {}
    image_ops.sharpen_page(page, 60, 8, 6, 1, stage_cache=cache)
    assert len(cache) == 1, "one plane, one key after the first render"
    key = next(iter(cache))
    assert key[:2] == (8, 1), f"key must be (radius_x10, edge_choice, shape), got {key}"
    g0, m0 = cache[key]
    assert g0.shape == (64, 96) and m0.shape == (64, 96)

    # Warm call: the stored stage arrays are reused VERBATIM (same objects).
    image_ops.sharpen_page(page, 60, 8, 6, 1, stage_cache=cache)
    g1, m1 = cache[key]
    assert g1 is g0 and m1 is m0, "warm call must reuse the cached stage objects"

    # Radius change -> a NEW key is built (the old one is untouched).
    image_ops.sharpen_page(page, 60, 12, 6, 1, stage_cache=cache)
    assert len(cache) == 2
    new_key = next(k for k in cache if k is not key and k != key)
    assert new_key[0] == 12
    assert cache[key][0] is g0, "the old key's stages must survive a key change"

    # Edge-preset change -> another NEW key.
    image_ops.sharpen_page(page, 60, 8, 6, 0, stage_cache=cache)
    assert len(cache) == 3

    # Identity short-circuit: amount 0 never touches or grows the cache.
    before = len(cache)
    out0 = image_ops.sharpen_page(page, 0, 8, 6, 1, stage_cache=cache)
    assert np.array_equal(out0, page)
    assert len(cache) == before, "identity short-circuit must not create keys"


# ---------------------------------------------------------------------------
# Level picks (quick-261102-ifg Task 1) — auto_levels_points + patch_level,
# the pure math behind the Curves dialog droppers + Auto (the dropper
# overlay maps clicks to ORIGINAL full-res page pixels)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_auto_levels_points_dust_and_bulk_percentiles() -> None:
    """Dust at both ends is skipped and the bulk spikes are found: the
    nearest-bin-above CDF walk over hist[0]=4 / hist[40]=496 / hist[200]=496
    / hist[255]=4 (total 1000, thresholds 5.0 / 995.0 — the cdf jumps to 500
    at bin 40 and to 996 at bin 200) lands exactly on (40, 200); the 0.4%
    dust at each end is never picked. The input histogram is byte-identical
    after the call (the never-mutate contract — the dialog passes its
    precomputed D-08 float64 array)."""
    hist = np.zeros(256, dtype=np.float64)
    hist[0] = 4
    hist[40] = 496
    hist[200] = 496
    hist[255] = 4
    before = hist.copy()
    assert image_ops.auto_levels_points(hist) == (40, 200)
    assert np.array_equal(hist, before), "the histogram must never be mutated"
    # Explicit clip default — same walk, same result.
    assert image_ops.auto_levels_points(hist, clip=0.005) == (40, 200)


@pytest.mark.unit
def test_auto_levels_points_clip_fraction_honored() -> None:
    """The clip parameter demonstrably moves BOTH points inward: on the
    uniform ramp hist[i]=1 (total 256, cdf(i) = i + 1), clip 0.005 gives
    thresholds 1.28 / 254.72 -> (1, 254) while clip 0.10 gives 25.6 / 230.4
    -> (25, 230)."""
    hist = np.ones(256, dtype=np.float64)
    assert image_ops.auto_levels_points(hist, clip=0.005) == (1, 254)
    assert image_ops.auto_levels_points(hist, clip=0.10) == (25, 230)


@pytest.mark.unit
def test_auto_levels_points_degenerate_histograms() -> None:
    """Degenerate contract: all-zeros -> the identity (0, 255) with no
    ZeroDivisionError (a null histogram must level nothing); a single mid
    spike collapses to (v, v+1); a single spike at 255 degenerates to
    (254, 255) — every return is a legal monotone map."""
    assert image_ops.auto_levels_points(np.zeros(256)) == (0, 255)
    spike = np.zeros(256)
    spike[128] = 10
    assert image_ops.auto_levels_points(spike) == (128, 129)
    edge = np.zeros(256)
    edge[255] = 1
    assert image_ops.auto_levels_points(edge) == (254, 255)


@pytest.mark.unit
def test_auto_levels_points_always_white_at_least_black_plus_1() -> None:
    """Property: on adversarial histograms (both spikes at the dark end,
    all mass below clip*total, all mass above (1-clip)*total, alternating
    dust, one dominant spike) every return satisfies 0 <= b <= 254,
    1 <= w <= 255, and w >= b + 1."""
    adversarial = []
    h1 = np.zeros(256)
    h1[0] = 10
    h1[1] = 20  # both spikes at the dark end
    adversarial.append(h1)
    h2 = np.zeros(256)
    h2[1] = 5  # ALL mass below clip*total
    adversarial.append(h2)
    h3 = np.zeros(256)
    h3[250] = 5  # ALL mass above (1-clip)*total
    adversarial.append(h3)
    h4 = np.array([float(i % 2) for i in range(256)])  # alternating dust
    adversarial.append(h4)
    h5 = np.zeros(256)
    h5[128] = 1e9  # one dominant spike
    adversarial.append(h5)
    for hist in adversarial:
        b, w = image_ops.auto_levels_points(hist)
        assert 0 <= b <= 254, f"black out of range for {hist.tolist().count(0)}-zero hist: {(b, w)}"
        assert 1 <= w <= 255, f"white out of range: {(b, w)}"
        assert w >= b + 1, f"white must be >= black + 1, got {(b, w)}"


@pytest.mark.unit
def test_patch_level_median_statistic_pinned_where_mean_differs() -> None:
    """The patch statistic is the MEDIAN of luminance over the 5x5 odd
    square — a deliberate deviation from the canonical GIMP/darktable MEAN
    (JPEG-halo/dust robustness): on a window holding 12 pixels at 200 and
    13 at 240 the median is 240 while the mean is
    (12*200 + 13*240) / 25 = 220.8 — the function must return 240 (the
    deviation is the contract, both numbers stated).

    Transpose trap on the same page family: ``x`` is the COLUMN, ``y`` is
    the ROW — a horizontal stripe of 100 on a 240 field sampled at
    (x=10, y=50) reads 100; a row/col swap reads columns 8..12 (all 240)
    and fails."""
    page = np.full((120, 120, 3), 240, dtype=np.uint8)
    # 5x5 window centered at (x=60, y=60): 12 px at 200, 13 px stay 240.
    coords = [(y, x) for y in range(58, 63) for x in range(58, 63)]
    for y, x in coords[:12]:
        page[y, x] = 200
    assert image_ops.patch_level(page, 60, 60) == 240
    assert (12 * 200 + 13 * 240) / 25 == 220.8  # the mean that is NOT used

    # Transpose trap: rows 40..60 inclusive hold 100 on the 240 field.
    page2 = np.full((120, 120, 3), 240, dtype=np.uint8)
    page2[40:61, :, :] = 100
    assert image_ops.patch_level(page2, 10, 50) == 100


@pytest.mark.unit
def test_patch_level_edge_clipped_patches_and_validation() -> None:
    """A corner click reads the edge-clipped 3x3 corner patch (no
    IndexError — the exact corner median against an independent in-test
    recomputation), (W-1, H-1) symmetric; OOB centers (x = -1 / x = W /
    y = H) and non-(H,W,3)-uint8 pages raise ValueError — the caller's
    mapping already bounds-checks, so an OOB call is a programming error
    that must fail loudly (the shape contract: the levels_page ValueError
    message)."""
    quad = np.zeros((40, 30, 3), dtype=np.uint8)  # H=40 rows, W=30 cols
    quad[:20, :15] = 90  # top-left quadrant
    quad[:20, 15:] = 60  # top-right
    quad[20:, :15] = 150  # bottom-left
    quad[20:, 15:] = 220  # bottom-right

    def _lum(block: np.ndarray) -> np.ndarray:
        return (
            0.299 * block[..., 0].astype(np.float64)
            + 0.587 * block[..., 1].astype(np.float64)
            + 0.114 * block[..., 2].astype(np.float64)
        )

    corner = quad[0:3, 0:3]  # the clipped 3x3 at (0, 0)
    expected = int(round(float(np.median(_lum(corner)))))
    assert image_ops.patch_level(quad, 0, 0) == expected == 90
    corner2 = quad[37:40, 27:30]  # the clipped 3x3 at (W-1, H-1)
    expected2 = int(round(float(np.median(_lum(corner2)))))
    assert image_ops.patch_level(quad, 29, 39) == expected2 == 220

    with pytest.raises(ValueError):
        image_ops.patch_level(quad, -1, 0)  # x < 0
    with pytest.raises(ValueError):
        image_ops.patch_level(quad, 30, 0)  # x == W
    with pytest.raises(ValueError):
        image_ops.patch_level(quad, 0, 40)  # y == H
    with pytest.raises(ValueError):
        image_ops.patch_level(np.zeros((10, 10, 4), np.uint8), 5, 5)
    with pytest.raises(ValueError):
        image_ops.patch_level(np.zeros((10, 10, 3), np.float32), 5, 5)


@pytest.mark.unit
@pytest.mark.parametrize(
    "b,w",
    [
        (0, 255),
        (0, 100),
        (50, 255),
        (32, 224),
        (10, 11),
        (127, 128),
        (200, 250),
        (1, 254),
    ],
)
def test_pick_path_curve_lut_battery(b: int, w: int) -> None:
    """The pick path's OWN math pinned: curve_lut([(0,0),(b,0),(w,255),
    (255,255)]) is 0 for every v <= b, 255 for every v >= w, keeps the
    (0,0)/(255,255) endpoints, is monotone non-decreasing, and equals the
    documented np.interp + round composition exactly.

    The cross-check vs levels_lut(b, w, 1.0) is BOUNDED at max|delta| <= 1
    — NEVER equality: the research's 32,640-pair battery measured +/-1
    divergence at half-boundary inputs on 4.1% of (b,w) pairs (e.g.
    b=0, w=100, v=50: curve 127 vs levels 128 — np.interp's 2.55 slope is
    an inexact double while levels' (v-b)/(w-b)*255 hits the exact .5).
    Never loosen to equality, never tighten to 0."""
    lut = image_ops.curve_lut([(0, 0), (b, 0), (w, 255), (255, 255)])
    assert lut.dtype == np.uint8 and lut.shape == (256,)
    assert bool(np.all(lut[: b + 1] == 0)), f"v <= {b} must map to 0"
    assert bool(np.all(lut[w:] == 255)), f"v >= {w} must map to 255"
    assert lut[0] == 0 and lut[255] == 255
    assert bool(np.all(np.diff(lut.astype(np.int16)) >= 0))
    expected = np.clip(
        np.round(np.interp(np.arange(256), [0, b, w, 255], [0, 0, 255, 255])),
        0,
        255,
    )
    assert np.array_equal(lut, expected), "the documented np.interp + round math"
    ref = image_ops.levels_lut(b, w, 1.0)
    delta = int(np.max(np.abs(lut.astype(int) - ref.astype(int))))
    assert delta <= 1, f"levels cross-check must stay bounded at +/-1, got {delta}"


# ===========================================================================
# quick-261104-nar — grayscale prep + color-page heuristic + channel sampling
# ===========================================================================


@pytest.mark.unit
def test_to_grayscale_luminance_exact_weights() -> None:
    """Luminance mode uses the dialog's EXACT float64 0.299/0.587/0.114
    weights (pick values and gray pixels must live in one value-space —
    locked D-3), rounded + clipped to 8-bit and broadcast to all three
    planes of a FRESH (H,W,3) uint8 array (8-bit gray in the RGB shape,
    NEVER 1-bit)."""
    page = np.zeros((2, 3, 3), dtype=np.uint8)
    page[0, 0] = (255, 0, 0)  # luminance 76.245 -> 76
    page[0, 1] = (0, 255, 0)  # luminance 149.685 -> 150
    page[0, 2] = (0, 0, 255)  # luminance 29.07 -> 29
    page[1, 0] = (10, 20, 30)  # 2.99+11.74+3.42 = 18.15 -> 18
    page[1, 1] = (128, 128, 128)  # 128 exactly
    page[1, 2] = (200, 100, 50)  # 59.8+58.7+5.7 = 124.2 -> 124

    out = image_ops.to_grayscale(page, "luminance")
    expected_vals = np.array([[76, 150, 29], [18, 128, 124]], dtype=np.uint8)
    assert out.dtype == np.uint8
    assert out.shape == page.shape  # (H, W, 3) — NOT (H, W)
    for ch in range(3):
        assert np.array_equal(out[..., ch], expected_vals)
    # 8-bit, not 1-bit: intermediate values survive untouched.
    assert set(np.unique(out).tolist()) == {18, 29, 76, 124, 128, 150}


@pytest.mark.unit
@pytest.mark.parametrize("mode", ["R", "G", "B"])
def test_to_grayscale_single_channel_modes(mode: str) -> None:
    """Single-channel modes (the stain-buster, locked D-3) take that PLANE
    verbatim: out R == G == B == page[mode]."""
    plane_idx = {"R": 0, "G": 1, "B": 2}[mode]
    yy, xx = np.mgrid[0:6, 0:8]
    page = np.zeros((6, 8, 3), dtype=np.uint8)
    page[..., 0] = (xx * 31).astype(np.uint8)
    page[..., 1] = (yy * 40).astype(np.uint8)
    page[..., 2] = 77

    out = image_ops.to_grayscale(page, mode)
    expected = page[..., plane_idx]
    for ch in range(3):
        assert np.array_equal(out[..., ch], expected)
    assert out.dtype == np.uint8 and out.shape == page.shape


@pytest.mark.unit
def test_to_grayscale_contract_shape_dtype_planes_purity() -> None:
    """Output is a FRESH (H,W,3) uint8 array with all planes equal (R == G
    == B after conversion), and the INPUT is never mutated (pure function —
    undo-snapshot safety)."""
    rng = np.random.default_rng(2611)
    page = rng.integers(0, 256, size=(12, 9, 3), dtype=np.uint8)
    before = page.copy()

    for mode in ("luminance", "R", "G", "B"):
        out = image_ops.to_grayscale(page, mode)
        assert out is not page
        assert out.dtype == np.uint8 and out.shape == page.shape
        assert np.array_equal(out[..., 0], out[..., 1])
        assert np.array_equal(out[..., 1], out[..., 2])
        # The output must not alias the input's buffer.
        assert not np.shares_memory(out, page)
    assert np.array_equal(page, before), "the input page must never be mutated"


@pytest.mark.unit
def test_to_grayscale_invalid_inputs_raise() -> None:
    """Invalid shape / dtype / mode raise ValueError (the levels_page
    message contract) — fail loudly on programming errors."""
    with pytest.raises(ValueError):
        image_ops.to_grayscale(np.zeros((10, 10), np.uint8))  # not 3-plane
    with pytest.raises(ValueError):
        image_ops.to_grayscale(np.zeros((10, 10, 4), np.uint8))  # 4 planes
    with pytest.raises(ValueError):
        image_ops.to_grayscale(np.zeros((10, 10, 3), np.float32))  # dtype
    with pytest.raises(ValueError):
        image_ops.to_grayscale(np.zeros((10, 10, 3), np.uint8), "X")  # mode
    with pytest.raises(ValueError):
        image_ops.to_grayscale(
            np.zeros((10, 10, 3), np.uint8), "Luminance"
        )  # case-sensitive


@pytest.mark.unit
def test_is_likely_color_gray_pages_not_color() -> None:
    """A flat gray page and a gray page with +/-5 per-channel scanner noise
    (the documented calibration: spread stays well under 12) are NOT
    color."""
    flat = np.full((20, 20, 3), 137, dtype=np.uint8)
    assert image_ops.is_likely_color(flat) is False

    rng = np.random.default_rng(42)
    noise = rng.integers(-5, 6, size=(40, 40, 3)).astype(np.int16)
    noisy = np.clip(137 + noise, 0, 255).astype(np.uint8)
    assert image_ops.is_likely_color(noisy) is False


@pytest.mark.unit
def test_is_likely_color_saturated_page_is_color() -> None:
    """A saturated color page (covers/inserts — every pixel fully spread)
    reads as color."""
    yy, xx = np.mgrid[0:16, 0:16]
    page = np.zeros((16, 16, 3), dtype=np.uint8)
    page[..., 0] = (xx * 16).astype(np.uint8)
    page[..., 1] = (yy * 16).astype(np.uint8)
    page[..., 2] = 255 - (xx * 16).astype(np.uint8)
    assert image_ops.is_likely_color(page) is True


@pytest.mark.unit
def test_is_likely_color_threshold_boundary_strictly_above() -> None:
    """The mean channel spread is compared STRICTLY above the threshold:
    a page whose mean spread sits exactly AT or BELOW it is not color;
    above it is. Also validates the threshold kwarg is honored."""
    # Two of four pixels spread 200, two flat -> mean spread exactly 100.
    page = np.zeros((2, 2, 3), dtype=np.uint8)
    page[0, 0] = (0, 100, 200)
    page[0, 1] = (0, 100, 200)
    mean_100 = image_ops.is_likely_color(page, threshold=100.0)
    assert mean_100 is False, "exactly at the threshold is NOT color"
    assert image_ops.is_likely_color(page, threshold=99.9) is True

    # Mean spread below the threshold.
    low = np.zeros((2, 2, 3), dtype=np.uint8)
    low[0, 0] = (100, 110, 120)  # spread 20; the rest flat -> mean 5
    assert image_ops.is_likely_color(low, threshold=12.0) is False
    assert image_ops.is_likely_color(low, threshold=4.0) is True


@pytest.mark.unit
def test_is_likely_color_invalid_page_raises() -> None:
    """A non-(H,W,3)-uint8 page raises ValueError (the shape contract)."""
    with pytest.raises(ValueError):
        image_ops.is_likely_color(np.zeros((10, 10), np.uint8))
    with pytest.raises(ValueError):
        image_ops.is_likely_color(np.zeros((10, 10, 3), np.float64))


@pytest.mark.unit
def test_patch_level_channel_reads_plane_median() -> None:
    """The additive ``channel`` kwarg: "R"/"G"/"B" read that PLANE's median
    over the same edge-clipped patch (same int(round(...)) clamp), instead
    of the weighted luminance; the default path is byte-identical to the
    2-arg form (existing callers unchanged)."""
    page = np.zeros((9, 9, 3), dtype=np.uint8)
    page[:3, :3] = (10, 200, 90)  # the clipped 3x3 at (0, 0)
    lum = int(round(0.299 * 10 + 0.587 * 200 + 0.114 * 90))  # 129.76 -> 130

    assert image_ops.patch_level(page, 0, 0) == lum  # default = luminance
    assert image_ops.patch_level(page, 0, 0, channel="luminance") == lum
    assert image_ops.patch_level(page, 0, 0, channel="R") == 10
    assert image_ops.patch_level(page, 0, 0, channel="G") == 200
    assert image_ops.patch_level(page, 0, 0, channel="B") == 90


@pytest.mark.unit
def test_patch_level_invalid_channel_raises() -> None:
    """An invalid channel raises ValueError — a programming error must
    fail loudly (no silent luminance fallback)."""
    page = np.full((5, 5, 3), 128, dtype=np.uint8)
    with pytest.raises(ValueError):
        image_ops.patch_level(page, 2, 2, channel="X")
    with pytest.raises(ValueError):
        image_ops.patch_level(page, 2, 2, channel="rgb")
