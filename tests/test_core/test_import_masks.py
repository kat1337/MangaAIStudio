"""Unit and round-trip tests for ``manga_ai_studio.tools.import_masks``.

All tests are pure stdlib + numpy + Pillow (zero Qt imports) and carry the
``unit`` marker so they run headlessly and fast.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from manga_ai_studio.core import project_io
from manga_ai_studio.core.box_model import PageBox, USER
from manga_ai_studio.core.mask_planes import unpack_binary
from manga_ai_studio.tools.import_masks import (
    decode_mask_image,
    discover_images,
    import_project,
    load_original_rgb,
    main,
    match_masks,
)
from panelcleaner.comic_text_detector.utils.textblock import TextBlock
from panelcleaner.structures import Box


# ------------------------------------------------------------------ helpers


def _save_rgb(path: Path, size: tuple[int, int] = (32, 24), color=(210, 200, 190)) -> None:
    Image.new("RGB", size, color).save(path)


def _save_rgba_stroke_mask(
    path: Path,
    size: tuple[int, int] = (32, 24),
    rect: tuple[int, int, int, int] = (4, 4, 14, 14),
    stroke_rgba: tuple[int, int, int, int] = (0, 0, 0, 255),
) -> None:
    """Create a Photoshop/Affinity-style transparent PNG with painted strokes."""
    arr = np.zeros((size[1], size[0], 4), dtype=np.uint8)
    x1, y1, x2, y2 = rect
    arr[y1:y2, x1:x2] = stroke_rgba
    Image.fromarray(arr, mode="RGBA").save(path)


def _save_luma_mask(
    path: Path,
    size: tuple[int, int] = (32, 24),
    rect: tuple[int, int, int, int] = (4, 4, 14, 14),
    *,
    bg: int = 0,
    fg: int = 255,
    mode: str = "L",
) -> None:
    arr = np.full((size[1], size[0]), bg, dtype=np.uint8)
    x1, y1, x2, y2 = rect
    arr[y1:y2, x1:x2] = fg
    img = Image.fromarray(arr, mode="L")
    if mode != "L":
        img = img.convert(mode)
    img.save(path)


# --------------------------------------- Test 1: Alpha mask auto-detection


@pytest.mark.unit
def test_decode_rgba_black_strokes_on_transparent_auto_alpha(tmp_path: Path) -> None:
    """Black strokes on transparent background decode via alpha -> 255."""
    mask_path = tmp_path / "page_01_mask.png"
    _save_rgba_stroke_mask(
        mask_path, size=(32, 24), rect=(4, 5, 14, 15), stroke_rgba=(0, 0, 0, 255)
    )

    mask_bin, resolved = decode_mask_image(mask_path, (32, 24), mode="auto")

    assert resolved == "alpha"
    assert mask_bin.shape == (24, 32)
    assert mask_bin.dtype == np.uint8
    assert set(np.unique(mask_bin).tolist()) == {0, 255}
    assert int((mask_bin == 255).sum()) == 100
    assert mask_bin[5:15, 4:14].min() == 255
    assert mask_bin[0, 0] == 0


@pytest.mark.unit
def test_decode_rgba_colored_and_empty_transparent_auto_alpha(tmp_path: Path) -> None:
    """Colored strokes and fully transparent RGBA layers both resolve to alpha."""
    colored = tmp_path / "colored.png"
    _save_rgba_stroke_mask(
        colored, size=(20, 16), rect=(2, 2, 8, 8), stroke_rgba=(220, 40, 120, 255)
    )
    mask_bin, resolved = decode_mask_image(colored, (20, 16), mode="auto")
    assert resolved == "alpha"
    assert int((mask_bin == 255).sum()) == 36

    empty = tmp_path / "empty.png"
    Image.new("RGBA", (20, 16), (0, 0, 0, 0)).save(empty)
    empty_bin, empty_resolved = decode_mask_image(empty, (20, 16), mode="auto")
    assert empty_resolved == "alpha"
    assert int(empty_bin.sum()) == 0


@pytest.mark.unit
def test_decode_opaque_rgba_falls_back_to_luma_and_alpha_mode_guard(
    tmp_path: Path,
) -> None:
    """Opaque RGBA (alpha==255 everywhere) falls back to luma in auto mode;
    explicit mode='alpha' on an image without an alpha channel raises ValueError.
    """
    opaque_rgba = tmp_path / "opaque_rgba.png"
    _save_luma_mask(opaque_rgba, size=(20, 16), rect=(2, 2, 10, 10), mode="RGBA")
    mask_bin, resolved = decode_mask_image(opaque_rgba, (20, 16), mode="auto")
    assert resolved == "luma"
    assert int((mask_bin == 255).sum()) == 64

    opaque_gray = tmp_path / "opaque_gray.png"
    _save_luma_mask(opaque_gray, size=(20, 16), rect=(2, 2, 10, 10), mode="L")
    with pytest.raises(ValueError, match="no alpha"):
        decode_mask_image(opaque_gray, (20, 16), mode="alpha")


# ------------------------------- Test 2: Luma auto-detection, invert, palette


@pytest.mark.unit
def test_decode_luma_grayscale_rgb_and_invert(tmp_path: Path) -> None:
    """Opaque grayscale/RGB white-on-black masks use luma; invert flips polarity."""
    gray_mask = tmp_path / "gray.png"
    _save_luma_mask(gray_mask, size=(24, 20), rect=(2, 2, 12, 10), bg=0, fg=255, mode="L")
    mask_bin, resolved = decode_mask_image(gray_mask, (24, 20), mode="auto")
    assert resolved == "luma"
    assert int((mask_bin == 255).sum()) == 80
    assert mask_bin[2:10, 2:12].min() == 255

    rgb_mask = tmp_path / "rgb.png"
    _save_luma_mask(rgb_mask, size=(24, 20), rect=(2, 2, 12, 10), bg=0, fg=255, mode="RGB")
    rgb_bin, rgb_resolved = decode_mask_image(rgb_mask, (24, 20), mode="auto")
    assert rgb_resolved == "luma"
    assert np.array_equal(rgb_bin, mask_bin)

    black_on_white = tmp_path / "bow.png"
    _save_luma_mask(
        black_on_white, size=(24, 20), rect=(2, 2, 12, 10), bg=255, fg=0, mode="L"
    )
    inv_bin, inv_resolved = decode_mask_image(
        black_on_white, (24, 20), mode="auto", invert=True
    )
    assert inv_resolved == "luma"
    assert np.array_equal(inv_bin, mask_bin)


@pytest.mark.unit
def test_decode_palette_transparency_uses_alpha_and_16bit_luma_scales(
    tmp_path: Path,
) -> None:
    """Palette PNG with transparency uses alpha in auto mode; 16-bit grayscale scales."""
    pal_arr = np.zeros((16, 20), dtype=np.uint8)
    pal_arr[4:10, 5:15] = 1
    pal_img = Image.fromarray(pal_arr, mode="P")
    # Palette index 0 = transparent background, index 1 = black painted stroke
    palette = [0, 0, 0] * 256
    pal_img.putpalette(palette)
    pal_path = tmp_path / "palette_mask.png"
    pal_img.save(pal_path, transparency=0)

    mask_bin, resolved = decode_mask_image(pal_path, (20, 16), mode="auto")
    assert resolved == "alpha"
    assert int((mask_bin == 255).sum()) == 60
    assert mask_bin[4:10, 5:15].min() == 255
    assert mask_bin[0, 0] == 0

    # 16-bit grayscale PNG: background 500 (~2 in 8-bit) vs stroke 60000 (~234 in 8-bit)
    arr16 = np.full((16, 20), 500, dtype=np.uint16)
    arr16[2:6, 2:7] = 60000
    gray16_path = tmp_path / "mask16.png"
    Image.fromarray(arr16).save(gray16_path)

    bin16, res16 = decode_mask_image(gray16_path, (20, 16), mode="auto")
    assert res16 == "luma"
    assert int((bin16 == 255).sum()) == 20
    assert bin16[2:6, 2:7].min() == 255
    assert bin16[0, 0] == 0


# ------------------------------ Test 3: Threshold, resize & security bounds


@pytest.mark.unit
def test_decode_threshold_splits_antialiased_edges(tmp_path: Path) -> None:
    """Custom thresholds cleanly split semi-transparent alpha values."""
    arr = np.zeros((10, 30, 4), dtype=np.uint8)
    arr[:, 0:10, 3] = 0
    arr[:, 10:20, 3] = 100
    arr[:, 20:30, 3] = 200
    mask_path = tmp_path / "aa.png"
    Image.fromarray(arr, mode="RGBA").save(mask_path)

    m128, _ = decode_mask_image(mask_path, (30, 10), threshold=128)
    assert int((m128 == 255).sum()) == 100  # only alpha=200 strip

    m80, _ = decode_mask_image(mask_path, (30, 10), threshold=80)
    assert int((m80 == 255).sum()) == 200  # alpha=100 and alpha=200 strips

    m220, _ = decode_mask_image(mask_path, (30, 10), threshold=220)
    assert int((m220 == 255).sum()) == 0

    with pytest.raises(ValueError, match="Threshold"):
        decode_mask_image(mask_path, (30, 10), threshold=0)
    with pytest.raises(ValueError, match="Threshold"):
        decode_mask_image(mask_path, (30, 10), threshold=256)
    with pytest.raises(ValueError, match="Invalid mask mode"):
        decode_mask_image(mask_path, (30, 10), mode="rgb")


@pytest.mark.unit
def test_decode_dimension_mismatch_rejects_or_resizes(tmp_path: Path) -> None:
    """Mismatched mask dimensions raise ValueError by default, resize when enabled."""
    mask_path = tmp_path / "half_res_mask.png"
    _save_rgba_stroke_mask(mask_path, size=(16, 12), rect=(0, 0, 8, 6))

    with pytest.raises(ValueError, match=r"half_res_mask\.png.*16x12.*32x24"):
        decode_mask_image(mask_path, (32, 24), resize=False)

    resized, resolved = decode_mask_image(mask_path, (32, 24), resize=True)
    assert resolved == "alpha"
    assert resized.shape == (24, 32)
    assert set(np.unique(resized).tolist()) == {0, 255}
    assert resized[0:12, 0:16].min() == 255
    assert resized[12:, :].max() == 0


@pytest.mark.unit
def test_security_bounds_dimensions_page_cap_and_non_recursive_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-QKN-01/T-QKN-03: dimension cap, page cap, and non-recursive suffix allowlist."""
    imgs = tmp_path / "imgs"
    masks = tmp_path / "masks"
    nested = imgs / "_mas_project"
    imgs.mkdir()
    masks.mkdir()
    nested.mkdir()

    _save_rgb(imgs / "page_10.png", (20, 20))
    _save_rgb(imgs / "page_2.png", (20, 20))
    (imgs / "notes.txt").write_text("ignore", encoding="utf-8")
    _save_rgb(nested / "nested_should_ignore.png", (20, 20))

    discovered = discover_images(imgs)
    assert [p.name for p in discovered] == ["page_2.png", "page_10.png"]

    # Dimension cap
    monkeypatch.setattr(project_io, "MAX_IMAGE_DIMENSION", 16)
    with pytest.raises(ValueError, match="outside allowed range"):
        load_original_rgb(imgs / "page_2.png")

    # Page count cap
    monkeypatch.setattr(project_io, "MAX_IMAGE_DIMENSION", 10000)
    monkeypatch.setattr(project_io, "MAX_PROJECT_PAGES", 1)
    with pytest.raises(ValueError, match="exceeding the maximum of 1"):
        match_masks(imgs, masks)


# -------------------------------------------------- Test 4: Matching rules


@pytest.mark.unit
def test_match_masks_stems_suffixes_custom_and_unmatched(tmp_path: Path) -> None:
    """Exact stems, default suffixes, custom suffix, maskless images, unmatched masks."""
    imgs = tmp_path / "imgs"
    masks = tmp_path / "masks"
    imgs.mkdir()
    masks.mkdir()

    for name in ("page_01.png", "Page_02.jpg", "page_03.png", "page_04.png", "page_05.png", "page_06.png"):
        _save_rgb(imgs / name)

    _save_rgba_stroke_mask(masks / "page_01.png")             # exact stem
    _save_rgba_stroke_mask(masks / "page_02_mask.png")        # _mask + case-insensitive
    _save_rgba_stroke_mask(masks / "page_03-mask.png")        # -mask
    _save_rgba_stroke_mask(masks / "page_04 mask.png")        # space mask
    _save_rgba_stroke_mask(masks / "page_05_clean.png")       # custom suffix
    _save_rgba_stroke_mask(masks / "orphan_mask.png")         # unmatched mask

    res = match_masks(imgs, masks, mask_suffixes=("_mask", "-mask", " mask", ".mask", "_clean"))
    paired = [(img.name, m.name if m else None) for img, m in res.pairs]
    assert paired == [
        ("page_01.png", "page_01.png"),
        ("Page_02.jpg", "page_02_mask.png"),
        ("page_03.png", "page_03-mask.png"),
        ("page_04.png", "page_04 mask.png"),
        ("page_05.png", "page_05_clean.png"),
        ("page_06.png", None),
    ]
    assert [p.name for p in res.unmatched_masks] == ["orphan_mask.png"]


@pytest.mark.unit
def test_match_masks_same_folder_mode_and_match_order(tmp_path: Path) -> None:
    """Same-folder mode separates suffix masks from originals; --match-order pairs positionally."""
    # Same-folder mode
    shared = tmp_path / "shared"
    shared.mkdir()
    _save_rgb(shared / "ch01_01.png")
    _save_rgb(shared / "ch01_02.png")
    _save_rgba_stroke_mask(shared / "ch01_01_mask.png")
    _save_rgba_stroke_mask(shared / "ch01_99_mask.png")

    res_same = match_masks(shared, shared)
    assert [(i.name, m.name if m else None) for i, m in res_same.pairs] == [
        ("ch01_01.png", "ch01_01_mask.png"),
        ("ch01_02.png", None),
    ]
    assert [p.name for p in res_same.unmatched_masks] == ["ch01_99_mask.png"]

    with pytest.raises(ValueError, match="same-folder"):
        match_masks(shared, shared, match_order=True)

    # Two-folder --match-order mode
    imgs = tmp_path / "imgs"
    masks = tmp_path / "masks"
    imgs.mkdir()
    masks.mkdir()
    _save_rgb(imgs / "scan_2.png")
    _save_rgb(imgs / "scan_10.png")
    _save_rgba_stroke_mask(masks / "layer_2.png")
    _save_rgba_stroke_mask(masks / "layer_10.png")

    res_ord = match_masks(imgs, masks, match_order=True)
    assert [(i.name, m.name if m else None) for i, m in res_ord.pairs] == [
        ("scan_2.png", "layer_2.png"),
        ("scan_10.png", "layer_10.png"),
    ]
    assert res_ord.unmatched_masks == []

    # Count mismatch under --match-order must raise
    _save_rgba_stroke_mask(masks / "layer_11.png")
    with pytest.raises(ValueError, match="equal image and mask counts"):
        match_masks(imgs, masks, match_order=True)


@pytest.mark.unit
def test_match_masks_rejects_duplicate_stems_and_mask_collisions(tmp_path: Path) -> None:
    """Duplicate image stems and colliding mask stems both raise ValueError."""
    imgs = tmp_path / "imgs"
    masks = tmp_path / "masks"
    imgs.mkdir()
    masks.mkdir()

    _save_rgb(imgs / "page_01.png")
    _save_rgb(imgs / "page_01.jpg")
    with pytest.raises(ValueError, match="Duplicate image stem"):
        match_masks(imgs, masks)

    (imgs / "page_01.jpg").unlink()
    _save_rgba_stroke_mask(masks / "page_01_mask.png")
    _save_rgba_stroke_mask(masks / "page_01-mask.png")
    with pytest.raises(ValueError, match="Multiple masks normalize"):
        match_masks(imgs, masks)


# ------------------------------------------ Test 5: Full MAS round-trip


@pytest.mark.unit
@pytest.mark.parametrize("plane", ["manual", "auto"])
def test_import_project_full_mas_round_trip(tmp_path: Path, plane: str) -> None:
    """Generated project loads cleanly through project_io with exact pixels,
    target mask plane, composite mask.bin, natural ordering, and verified original.
    """
    imgs = tmp_path / "chapter_07"
    masks = tmp_path / "ps_masks"
    imgs.mkdir()
    masks.mkdir()

    # Deliberately create 1, 2, 10 to verify natural ordering
    img1 = np.full((24, 32, 3), [120, 140, 160], dtype=np.uint8)
    img1[0:4, 0:4] = [10, 20, 30]
    Image.fromarray(img1, mode="RGB").save(imgs / "page_1.png")
    _save_rgb(imgs / "page_2.png", (32, 24), (80, 90, 100))
    _save_rgb(imgs / "page_10.png", (32, 24), (50, 60, 70))

    _save_rgba_stroke_mask(masks / "page_1_mask.png", (32, 24), rect=(4, 4, 14, 14))
    _save_luma_mask(masks / "page_2.png", (32, 24), rect=(10, 6, 20, 16))
    # page_10 intentionally has no mask

    summary = import_project(imgs, masks, plane=plane)
    assert summary.project_name == "chapter_07"
    assert summary.manifest_path == imgs / "_mas_project" / "manifest.json"
    assert not summary.dry_run

    # MAS Open Folder discovery finds the project manifest immediately
    found = project_io.find_project_manifest(imgs)
    assert found == summary.manifest_path

    manifest = project_io.load_project(found)
    assert manifest["name"] == "chapter_07"
    assert [p["name"] for p in manifest["pages"]] == ["page_1", "page_2", "page_10"]

    # Page 1: transparent alpha mask + exact RGB + verified original
    p1 = project_io.parse_page_entries(
        project_io.load_page_file(found.parent / "page_1.mas")
    )
    with Image.open(BytesIO(p1["image_png"])) as decoded_img:
        assert np.array_equal(np.asarray(decoded_img.convert("RGB")), img1)
    assert p1["mask"].shape == (24, 32)
    assert int((p1["mask"] == 255).sum()) == 100
    assert p1["mask"][4:14, 4:14].min() == 255
    assert p1["original"] is not None
    assert p1["original"]["path"] == "../page_1.png"
    assert project_io.verify_original(
        p1["original"]["path"], p1["original"]["sha256"], base_dir=found.parent
    )

    if plane == "manual":
        assert p1["manual_packed"] is not None
        assert p1["auto_packed"] is None
        assert np.array_equal(unpack_binary(p1["manual_packed"], 24, 32), p1["mask"])
    else:
        assert p1["auto_packed"] is not None
        assert p1["manual_packed"] is None
        assert np.array_equal(unpack_binary(p1["auto_packed"], 24, 32), p1["mask"])

    # Page 2: opaque luma mask
    p2 = project_io.parse_page_entries(
        project_io.load_page_file(found.parent / "page_2.mas")
    )
    assert int((p2["mask"] == 255).sum()) == 100
    assert p2["mask"][6:16, 10:20].min() == 255

    # Page 10: maskless page included cleanly
    p10 = project_io.parse_page_entries(
        project_io.load_page_file(found.parent / "page_10.mas")
    )
    assert p10["mask"] is None
    assert p10["manual_packed"] is None
    assert p10["auto_packed"] is None
    assert p10["original"] is not None
    assert p10["original"]["path"] == "../page_10.png"
    assert project_io.verify_original(
        p10["original"]["path"], p10["original"]["sha256"], base_dir=found.parent
    )

    # Moving the chapter folder keeps relative original references valid
    moved = tmp_path / "relocated_chapter_07"
    imgs.rename(moved)
    moved_project = moved / "_mas_project"
    assert project_io.resolve_original(
        p1["original"]["path"],
        p1["original"]["sha256"],
        base_dir=moved_project,
    ) == (moved / "page_1.png").resolve()


# ---------------------------- Test 6: Existing project safety, merge, dry-run


@pytest.mark.unit
def test_existing_project_guard_overwrite_and_dry_run(tmp_path: Path) -> None:
    """Refuses to clobber existing project without --overwrite/--merge; --dry-run writes nothing."""
    imgs = tmp_path / "imgs"
    masks = tmp_path / "masks"
    imgs.mkdir()
    masks.mkdir()
    _save_rgb(imgs / "p1.png", (24, 20))
    _save_rgba_stroke_mask(masks / "p1_mask.png", (24, 20), rect=(2, 2, 10, 10))

    # Dry run creates no output directory at all
    dry_summary = import_project(imgs, masks, dry_run=True)
    assert dry_summary.dry_run is True
    assert not (imgs / "_mas_project").exists()
    assert len(dry_summary.pages) == 1
    assert dry_summary.pages[0].mask_mode == "alpha"

    # Real import
    import_project(imgs, masks)
    assert (imgs / "_mas_project" / "manifest.json").is_file()

    # Re-running without flags refuses
    with pytest.raises(FileExistsError, match="--overwrite.*--merge"):
        import_project(imgs, masks)

    # Passing both flags is rejected
    with pytest.raises(ValueError, match="Cannot specify both"):
        import_project(imgs, masks, overwrite=True, merge=True)

    # --overwrite succeeds with updated mask
    _save_rgba_stroke_mask(masks / "p1_mask.png", (24, 20), rect=(0, 0, 24, 10))
    import_project(imgs, masks, overwrite=True)
    parsed = project_io.parse_page_entries(
        project_io.load_page_file(imgs / "_mas_project" / "p1.mas")
    )
    assert int((parsed["mask"] == 255).sum()) == 240


@pytest.mark.unit
def test_merge_preserves_boxes_untouched_planes_untouched_pages_and_extra_pages(
    tmp_path: Path,
) -> None:
    """--merge updates only the target plane and recomposes manual | (auto & ~erase)
    while preserving PageBox entries, untouched planes, maskless existing pages,
    and extra manifest pages.
    """
    imgs = tmp_path / "imgs"
    masks = tmp_path / "masks"
    project_dir = imgs / "_mas_project"
    imgs.mkdir()
    masks.mkdir()

    _save_rgb(imgs / "page_01.png", (32, 24), (100, 110, 120))
    _save_rgb(imgs / "page_02.png", (32, 24), (130, 140, 150))
    _save_rgb(imgs / "page_03.png", (32, 24), (160, 170, 180))  # new page

    # Seed an existing MAS project with page_01 (box + auto + erase + raw),
    # page_02 (untouched), and page_extra (not present in imgs/).
    tb = TextBlock(
        [2, 3, 20, 18],
        lines=[[[2, 3], [20, 3], [20, 18], [2, 18]]],
        vertical=True,
        language="ja",
        font_size=12,
        text="テスト",
        translation="Test",
    )
    seeded_box = PageBox(
        box=Box(2, 3, 20, 18),
        origin=USER,
        payload=tb,
        edited=True,
        bubble_no=7,
        manual_override=True,
    )

    h, w = 24, 32
    auto_bin = np.zeros((h, w), dtype=np.uint8)
    auto_bin[0:8, 0:8] = 255  # 64 px
    erase_bin = np.zeros((h, w), dtype=np.uint8)
    erase_bin[0:4, 0:4] = 255  # erases 16 px of auto_bin -> 48 px effective auto
    raw_bin = np.zeros((h, w), dtype=np.uint8)
    raw_bin[0:6, 0:6] = 255
    initial_composite = np.where((auto_bin > 0) & (erase_bin == 0), np.uint8(255), np.uint8(0))

    p1_entries = project_io.build_page_entries(
        {
            "boxes": [seeded_box],
            "image_rgb": load_original_rgb(imgs / "page_01.png"),
            "mask_bin": initial_composite,
            "geometry_altered": False,
            "original_path": (imgs / "page_01.png").resolve(),
            "original_sha256": project_io.sha256_file(imgs / "page_01.png"),
            "raw_binary": raw_bin,
            "auto_binary": auto_bin,
            "erase_binary": erase_bin,
        }
    )
    p2_entries = project_io.build_page_entries(
        {
            "boxes": [],
            "image_rgb": load_original_rgb(imgs / "page_02.png"),
            "mask_bin": None,
            "geometry_altered": False,
            "original_path": (imgs / "page_02.png").resolve(),
            "original_sha256": project_io.sha256_file(imgs / "page_02.png"),
        }
    )
    extra_entries = project_io.build_page_entries(
        {
            "boxes": [],
            "image_rgb": np.full((16, 16, 3), 255, dtype=np.uint8),
            "mask_bin": None,
            "geometry_altered": False,
            "original_path": None,
            "original_sha256": None,
        }
    )
    project_io.save_project(
        project_dir,
        "Existing Chapter",
        [("page_01", p1_entries), ("page_02", p2_entries), ("page_extra", extra_entries)],
    )
    p2_bytes_before = (project_dir / "page_02.mas").read_bytes()
    extra_bytes_before = (project_dir / "page_extra.mas").read_bytes()

    # Provide new manual masks for page_01 (overlaps erase region too!) and page_03
    _save_rgba_stroke_mask(masks / "page_01_mask.png", (32, 24), rect=(0, 0, 2, 2))
    # Plus a separate region: rebuild with both [0:2, 0:2] and [12:18, 14:22]
    manual_rgba = np.zeros((h, w, 4), dtype=np.uint8)
    manual_rgba[0:2, 0:2] = (0, 0, 0, 255)       # overlaps erase_bin -> manual is UNCONDITIONAL
    manual_rgba[12:18, 14:22] = (0, 0, 0, 255)   # 48 px distinct manual stroke
    Image.fromarray(manual_rgba, mode="RGBA").save(masks / "page_01_mask.png")
    _save_rgba_stroke_mask(masks / "page_03_mask.png", (32, 24), rect=(4, 4, 12, 12))

    summary = import_project(imgs, masks, merge=True, plane="manual")
    assert summary.project_name == "Existing Chapter"
    assert summary.preserved_extra_pages == ["page_extra"]
    actions = {r.stem: r.action for r in summary.pages}
    assert actions == {"page_01": "merged", "page_02": "preserved", "page_03": "added"}

    manifest = project_io.load_project(project_dir / "manifest.json")
    assert [p["name"] for p in manifest["pages"]] == [
        "page_01",
        "page_02",
        "page_extra",
        "page_03",
    ]

    # Verify page_01 preserved box + raw/auto/erase planes + updated manual + recomposed composite
    p1 = project_io.parse_page_entries(project_io.load_page_file(project_dir / "page_01.mas"))
    restored_boxes = [project_io.json_to_pagebox(b) for b in p1["meta"]["boxes"]]
    assert len(restored_boxes) == 1
    rb = restored_boxes[0]
    assert rb.box.as_tuple == (2, 3, 20, 18)
    assert rb.origin == USER
    assert rb.edited is True
    assert rb.bubble_no == 7
    assert rb.manual_override is True
    assert rb.payload is not None
    assert rb.payload.text == "テスト"
    assert rb.payload.translation == "Test"

    restored_raw = unpack_binary(p1["raw_packed"], h, w)
    restored_auto = unpack_binary(p1["auto_packed"], h, w)
    restored_erase = unpack_binary(p1["erase_packed"], h, w)
    restored_manual = unpack_binary(p1["manual_packed"], h, w)
    assert np.array_equal(restored_raw, raw_bin)
    assert np.array_equal(restored_auto, auto_bin)
    assert np.array_equal(restored_erase, erase_bin)

    expected_manual = np.where(manual_rgba[:, :, 3] >= 128, np.uint8(255), np.uint8(0))
    assert np.array_equal(restored_manual, expected_manual)

    expected_composite = np.where(
        (expected_manual > 0) | ((auto_bin > 0) & (erase_bin == 0)),
        np.uint8(255),
        np.uint8(0),
    )
    assert np.array_equal(p1["mask"], expected_composite)
    # Confirm manual beats erase at (0, 0)
    assert p1["mask"][0, 0] == 255
    # Confirm erase still suppresses auto at (3, 3)
    assert p1["mask"][3, 3] == 0

    # Untouched existing page_02 and extra page_extra stayed byte-identical on disk
    assert (project_dir / "page_02.mas").read_bytes() == p2_bytes_before
    assert (project_dir / "page_extra.mas").read_bytes() == extra_bytes_before

    # New page_03 was added cleanly
    p3 = project_io.parse_page_entries(project_io.load_page_file(project_dir / "page_03.mas"))
    assert int((p3["mask"] == 255).sum()) == 64


# ------------------------------------------------ Test 7: CLI main() smoke


@pytest.mark.unit
def test_cli_main_success_and_error_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI main() returns 0 on valid runs and 1 with stderr message on errors."""
    imgs = tmp_path / "ch1"
    masks = tmp_path / "m1"
    imgs.mkdir()
    masks.mkdir()
    _save_rgb(imgs / "001.png", (24, 20))
    _save_rgba_stroke_mask(masks / "001_clean.png", (24, 20), rect=(2, 2, 12, 12))

    # Dry run first
    rc_dry = main([str(imgs), str(masks), "--mask-suffix", "_clean", "--dry-run"])
    assert rc_dry == 0
    out_dry = capsys.readouterr().out
    assert "[DRY RUN]" in out_dry
    assert "001_clean.png" in out_dry
    assert not (imgs / "_mas_project").exists()

    # Real run
    rc_ok = main([str(imgs), str(masks), "--mask-suffix", "_clean"])
    assert rc_ok == 0
    out_ok = capsys.readouterr().out
    assert "Wrote MAS project:" in out_ok
    assert "File -> Open Folder" in out_ok
    assert (imgs / "_mas_project" / "manifest.json").is_file()

    # Re-run without --overwrite / --merge -> exit 1 with error on stderr
    rc_exists = main([str(imgs), str(masks), "--mask-suffix", "_clean"])
    assert rc_exists == 1
    err_exists = capsys.readouterr().err
    assert "Error:" in err_exists
    assert "--overwrite" in err_exists

    # Missing directory -> exit 1 with error on stderr
    rc_missing = main([str(tmp_path / "nonexistent"), str(masks)])
    assert rc_missing == 1
    err_missing = capsys.readouterr().err
    assert "Error:" in err_missing


@pytest.mark.unit
def test_dry_run_validates_mismatched_masks_without_creating_output(tmp_path: Path) -> None:
    """--dry-run catches mismatched mask dimensions while writing nothing."""
    imgs = tmp_path / "imgs"
    masks = tmp_path / "masks"
    imgs.mkdir()
    masks.mkdir()
    _save_rgb(imgs / "p1.png", (32, 24))
    _save_rgba_stroke_mask(masks / "p1_mask.png", (16, 12))

    with pytest.raises(ValueError, match="16x12.*32x24"):
        import_project(imgs, masks, dry_run=True)
    assert not (imgs / "_mas_project").exists()


@pytest.mark.unit
def test_merge_auto_plane_preserves_manual_plane_and_cli_custom_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--merge --plane auto updates automask.bin while keeping manualmask.bin intact,
    and custom -o prints the Open Project hint.
    """
    imgs = tmp_path / "pages"
    masks_manual = tmp_path / "masks_manual"
    masks_auto = tmp_path / "masks_auto"
    custom_out = tmp_path / "external_proj"
    imgs.mkdir()
    masks_manual.mkdir()
    masks_auto.mkdir()

    _save_rgb(imgs / "p1.png", (24, 20))
    _save_rgba_stroke_mask(masks_manual / "p1_manual.png", (24, 20), rect=(0, 0, 6, 6))
    _save_luma_mask(masks_auto / "p1_auto.png", (24, 20), rect=(10, 10, 18, 18))

    rc1 = main(
        [
            str(imgs),
            str(masks_manual),
            "-o",
            str(custom_out),
            "--name",
            "Custom Vol",
            "--mask-suffix",
            "_manual,_auto",
        ]
    )
    assert rc1 == 0
    out1 = capsys.readouterr().out
    assert "File -> Open Project..." in out1
    assert "Custom Vol" in out1

    rc2 = main(
        [
            str(imgs),
            str(masks_auto),
            "-o",
            str(custom_out),
            "--plane",
            "auto",
            "--merge",
            "--mask-suffix",
            "_manual,_auto",
        ]
    )
    assert rc2 == 0
    capsys.readouterr()

    parsed = project_io.parse_page_entries(
        project_io.load_page_file(custom_out / "p1.mas")
    )
    manual = unpack_binary(parsed["manual_packed"], 20, 24)
    auto = unpack_binary(parsed["auto_packed"], 20, 24)
    assert int((manual == 255).sum()) == 36
    assert int((auto == 255).sum()) == 64
    assert np.array_equal(parsed["mask"], np.where((manual > 0) | (auto > 0), np.uint8(255), np.uint8(0)))

