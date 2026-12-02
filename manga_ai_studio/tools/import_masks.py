"""Headless CLI importer for original page images + Photoshop/Affinity masks.

Builds a ready-to-open Manga AI Studio project (``_mas_project/manifest.json``
+ ``<stem>.mas`` files) directly from a folder of original page images and a
folder of exported mask layers, reusing :mod:`manga_ai_studio.core.project_io`
so ``File -> Open Folder`` on the images folder opens the project immediately
with masks on the manual plane and ``Show Original`` checksum-verified.

Dependency contract: imports ONLY stdlib + numpy + Pillow + natsort +
:mod:`manga_ai_studio.core.project_io` + :mod:`manga_ai_studio.core.mask_planes`
(strictly Qt-free, torch-free, and headless-testable).

Licensing: Manga AI Studio is a derivative of PanelCleaner (GPL v3); this
module is our own GPL v3 code and must carry that attribution in all
distributions.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import sys
from typing import Sequence

import numpy as np
from natsort import natsorted, ns
from PIL import Image, ImageOps, UnidentifiedImageError

from manga_ai_studio.core import project_io
from manga_ai_studio.core.mask_planes import unpack_binary

DEFAULT_MASK_SUFFIXES: tuple[str, ...] = ("_mask", "-mask", " mask", ".mask")

_VALID_PLANES = ("manual", "auto")
_VALID_MASK_MODES = ("auto", "alpha", "luma")

__all__ = [
    "DEFAULT_MASK_SUFFIXES",
    "MatchResult",
    "PageImportReport",
    "ImportSummary",
    "discover_images",
    "match_masks",
    "load_original_rgb",
    "decode_mask_image",
    "import_project",
    "build_arg_parser",
    "main",
]


@dataclass(frozen=True)
class MatchResult:
    """Result of pairing original page images with exported mask files."""

    pairs: list[tuple[Path, Path | None]]
    unmatched_masks: list[Path]


@dataclass(frozen=True)
class PageImportReport:
    """Per-page summary produced by :func:`import_project`."""

    stem: str
    image_path: Path
    mask_path: Path | None
    image_size: tuple[int, int]  # (w, h)
    mask_mode: str | None
    coverage_pct: float | None
    action: str  # "imported" | "merged" | "preserved" | "added" | "dry-run"


@dataclass(frozen=True)
class ImportSummary:
    """Overall summary returned by :func:`import_project`."""

    output_dir: Path
    manifest_path: Path
    project_name: str
    plane: str
    dry_run: bool
    pages: list[PageImportReport]
    unmatched_masks: list[Path]
    preserved_extra_pages: list[str]


def discover_images(directory: Path) -> list[Path]:
    """Return naturally-sorted regular image files directly inside ``directory``.

    Never recurses into subdirectories (T-QKN-03: avoids picking up files inside
    ``_mas_project/`` or nested folders) and allowlists regular files whose
    lowercased suffix is in :data:`project_io._IMAGE_SUFFIXES`.
    """
    directory = Path(directory)
    if not directory.exists():
        raise FileNotFoundError(f"Directory does not exist: {directory}")
    if not directory.is_dir():
        raise NotADirectoryError(f"Path is not a directory: {directory}")

    found = [
        entry
        for entry in directory.iterdir()
        if entry.is_file() and entry.suffix.lower() in project_io._IMAGE_SUFFIXES
    ]
    return list(natsorted(found, key=lambda p: p.name, alg=ns.IGNORECASE))


def _normalize_suffixes(mask_suffixes: Sequence[str]) -> tuple[str, ...]:
    """Filter empty suffixes and order longest-first for unambiguous stripping."""
    unique: list[str] = []
    seen: set[str] = set()
    for suffix in mask_suffixes:
        if not suffix:
            continue
        low = suffix.lower()
        if low not in seen:
            unique.append(suffix)
            seen.add(low)
    unique.sort(key=len, reverse=True)
    return tuple(unique)


def _strip_mask_suffix(
    stem: str, ordered_suffixes: tuple[str, ...]
) -> tuple[str, bool]:
    """Strip the longest matching mask suffix from ``stem`` (case-insensitive).

    Returns ``(stripped_stem, True)`` when a suffix matched and left a non-empty
    base stem, or ``(stem, False)`` otherwise.
    """
    stem_lower = stem.lower()
    for suffix in ordered_suffixes:
        if stem_lower.endswith(suffix.lower()):
            base = stem[: len(stem) - len(suffix)]
            if base:
                return base, True
    return stem, False


def _validate_original_images(images: list[Path], images_dir: Path) -> None:
    """Enforce non-empty, unique-stem (case-insensitive), and page-cap guards."""
    if not images:
        raise ValueError(f"No original images found in: {images_dir}")

    seen_stems: dict[str, Path] = {}
    for img_path in images:
        key = img_path.stem.lower()
        if key in seen_stems:
            raise ValueError(
                f"Duplicate image stem '{img_path.stem}' in {images_dir}: "
                f"'{seen_stems[key].name}' and '{img_path.name}' "
                "(MAS requires unique page stems)"
            )
        seen_stems[key] = img_path

    if len(images) > project_io.MAX_PROJECT_PAGES:
        raise ValueError(
            f"Found {len(images)} images in {images_dir}, exceeding the "
            f"maximum of {project_io.MAX_PROJECT_PAGES} pages per project"
        )


def match_masks(
    images_dir: Path,
    masks_dir: Path,
    *,
    mask_suffixes: Sequence[str] = DEFAULT_MASK_SUFFIXES,
    match_order: bool = False,
) -> MatchResult:
    """Pair original page images in ``images_dir`` with masks in ``masks_dir``.

    Supports both two-folder mode (separate original/mask directories) and
    same-folder mode (masks distinguished by ``mask_suffixes``).
    """
    images_path = Path(images_dir)
    masks_path = Path(masks_dir)

    # Validate directories early before resolving/comparing.
    if not images_path.exists():
        raise FileNotFoundError(f"Images directory does not exist: {images_path}")
    if not images_path.is_dir():
        raise NotADirectoryError(f"Images path is not a directory: {images_path}")
    if not masks_path.exists():
        raise FileNotFoundError(f"Masks directory does not exist: {masks_path}")
    if not masks_path.is_dir():
        raise NotADirectoryError(f"Masks path is not a directory: {masks_path}")

    ordered_suffixes = _normalize_suffixes(mask_suffixes)
    same_folder = images_path.resolve() == masks_path.resolve()

    if same_folder:
        if match_order:
            raise ValueError(
                "Cannot combine --match-order with same-folder mode "
                "(images and masks directories are the same)"
            )
        all_files = discover_images(images_path)
        originals: list[Path] = []
        mask_files: list[Path] = []
        for path in all_files:
            _, is_mask = _strip_mask_suffix(path.stem, ordered_suffixes)
            if is_mask:
                mask_files.append(path)
            else:
                originals.append(path)

        _validate_original_images(originals, images_path)

        mask_map: dict[str, Path] = {}
        for mask_path in mask_files:
            base_stem, _ = _strip_mask_suffix(mask_path.stem, ordered_suffixes)
            key = base_stem.lower()
            if key in mask_map:
                raise ValueError(
                    f"Multiple masks normalize to the same page stem "
                    f"'{base_stem}': '{mask_map[key].name}' and '{mask_path.name}'"
                )
            mask_map[key] = mask_path

        pairs: list[tuple[Path, Path | None]] = []
        for img_path in originals:
            matched = mask_map.pop(img_path.stem.lower(), None)
            pairs.append((img_path, matched))

        return MatchResult(pairs=pairs, unmatched_masks=list(mask_map.values()))

    # Two-folder mode
    images = discover_images(images_path)
    masks = discover_images(masks_path)
    _validate_original_images(images, images_path)

    if match_order:
        if len(images) != len(masks):
            raise ValueError(
                f"--match-order requires equal image and mask counts, but "
                f"found {len(images)} images and {len(masks)} masks"
            )
        return MatchResult(
            pairs=list(zip(images, masks)),
            unmatched_masks=[],
        )

    image_stems = {img.stem.lower() for img in images}
    mask_map = {}
    for mask_path in masks:
        raw_key = mask_path.stem.lower()
        if raw_key in image_stems:
            target_key = raw_key
            display_stem = mask_path.stem
        else:
            stripped, was_stripped = _strip_mask_suffix(
                mask_path.stem, ordered_suffixes
            )
            target_key = stripped.lower() if was_stripped else raw_key
            display_stem = stripped if was_stripped else mask_path.stem

        if target_key in mask_map:
            raise ValueError(
                f"Multiple masks normalize to the same page stem "
                f"'{display_stem}': '{mask_map[target_key].name}' and "
                f"'{mask_path.name}'"
            )
        mask_map[target_key] = mask_path

    pairs = []
    for img_path in images:
        matched = mask_map.pop(img_path.stem.lower(), None)
        pairs.append((img_path, matched))

    return MatchResult(pairs=pairs, unmatched_masks=list(mask_map.values()))


def _validate_dimensions(w: int, h: int, label: str) -> None:
    if not (
        1 <= w <= project_io.MAX_IMAGE_DIMENSION
        and 1 <= h <= project_io.MAX_IMAGE_DIMENSION
    ):
        raise ValueError(
            f"{label} dimensions {w}x{h} outside allowed range "
            f"1..{project_io.MAX_IMAGE_DIMENSION}"
        )


def load_original_rgb(image_path: Path) -> np.ndarray:
    """Open an original page image via Pillow and return contiguous RGB uint8.

    Applies EXIF orientation, keeps PIL's default ``MAX_IMAGE_PIXELS`` bomb
    guard active, and enforces :data:`project_io.MAX_IMAGE_DIMENSION`
    (T-QKN-01).
    """
    image_path = Path(image_path)
    with Image.open(image_path) as opened:
        img = ImageOps.exif_transpose(opened)
        w, h = img.size
        _validate_dimensions(w, h, f"Image '{image_path.name}'")
        rgb = img.convert("RGB")
        return np.ascontiguousarray(np.asarray(rgb, dtype=np.uint8))


def _to_luma_image(img: Image.Image) -> Image.Image:
    """Convert a PIL image to 8-bit grayscale ('L'), scaling 16-bit PNGs."""
    if img.mode.startswith("I;16"):
        arr16 = np.asarray(img, dtype=np.uint16)
        return Image.fromarray((arr16 >> 8).astype(np.uint8), mode="L")
    if img.mode == "I":
        arr32 = np.asarray(img, dtype=np.int32)
        if arr32.size > 0 and int(arr32.max()) > 255:
            scaled = (np.clip(arr32, 0, 65535) >> 8).astype(np.uint8)
        else:
            scaled = np.clip(arr32, 0, 255).astype(np.uint8)
        return Image.fromarray(scaled, mode="L")
    return img.convert("L")


def decode_mask_image(
    mask_path: Path,
    target_size: tuple[int, int],
    *,
    mode: str = "auto",
    threshold: int = 128,
    invert: bool = False,
    resize: bool = False,
) -> tuple[np.ndarray, str]:
    """Decode an exported Photoshop/Affinity mask into an ``(H, W)`` 0/255 array.

    Returns ``(mask_bin, resolved_mode)`` where ``resolved_mode`` is ``"alpha"``
    or ``"luma"``.

    - ``mode == "auto"``: uses the alpha channel when usable transparency is
      present (``alpha.min() < 255`` across RGBA, LA, palette/grey transparency),
      otherwise falls back to grayscale luminance.
    - ``mode == "alpha"``: requires an alpha band or transparency metadata and
      thresholds the alpha channel.
    - ``mode == "luma"``: thresholds grayscale luminance.
    """
    mask_path = Path(mask_path)
    if mode not in _VALID_MASK_MODES:
        raise ValueError(
            f"Invalid mask mode {mode!r}; expected one of {_VALID_MASK_MODES}"
        )
    if (
        isinstance(threshold, bool)
        or not isinstance(threshold, int)
        or not (1 <= threshold <= 255)
    ):
        raise ValueError(
            f"Threshold must be an integer in 1..255, got {threshold!r}"
        )

    target_w, target_h = target_size
    _validate_dimensions(target_w, target_h, "Target image")

    with Image.open(mask_path) as opened:
        img = ImageOps.exif_transpose(opened)
        mw, mh = img.size
        _validate_dimensions(mw, mh, f"Mask '{mask_path.name}'")

        if (mw, mh) != (target_w, target_h) and not resize:
            raise ValueError(
                f"Mask '{mask_path.name}' dimensions {mw}x{mh} do not match "
                f"page image dimensions {target_w}x{target_h} "
                "(pass --resize-masks to resize)"
            )

        has_alpha_source = ("A" in img.getbands()) or ("transparency" in img.info)

        if mode == "alpha":
            if not has_alpha_source:
                raise ValueError(
                    f"Mask '{mask_path.name}' has no alpha or transparency "
                    f"channel (mode={img.mode!r})"
                )
            rgba = img.convert("RGBA")
            if rgba.size != (target_w, target_h):
                rgba = rgba.resize((target_w, target_h), Image.Resampling.NEAREST)
            channel = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
            resolved_mode = "alpha"
        elif mode == "luma":
            gray = _to_luma_image(img)
            if gray.size != (target_w, target_h):
                gray = gray.resize((target_w, target_h), Image.Resampling.NEAREST)
            channel = np.asarray(gray, dtype=np.uint8)
            resolved_mode = "luma"
        else:
            # auto mode
            if has_alpha_source:
                rgba = img.convert("RGBA")
                alpha_arr = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
                if int(alpha_arr.min()) < 255:
                    if rgba.size != (target_w, target_h):
                        rgba = rgba.resize(
                            (target_w, target_h), Image.Resampling.NEAREST
                        )
                        alpha_arr = np.asarray(
                            rgba.getchannel("A"), dtype=np.uint8
                        )
                    channel = alpha_arr
                    resolved_mode = "alpha"
                else:
                    gray = rgba.convert("L")
                    if gray.size != (target_w, target_h):
                        gray = gray.resize(
                            (target_w, target_h), Image.Resampling.NEAREST
                        )
                    channel = np.asarray(gray, dtype=np.uint8)
                    resolved_mode = "luma"
            else:
                gray = _to_luma_image(img)
                if gray.size != (target_w, target_h):
                    gray = gray.resize(
                        (target_w, target_h), Image.Resampling.NEAREST
                    )
                channel = np.asarray(gray, dtype=np.uint8)
                resolved_mode = "luma"

    mask_bin = np.where(channel >= threshold, np.uint8(255), np.uint8(0))
    if invert:
        mask_bin = np.uint8(255) - mask_bin
    mask_bin = np.ascontiguousarray(mask_bin, dtype=np.uint8)
    return mask_bin, resolved_mode


def _compose_mask_planes(
    h: int,
    w: int,
    *,
    manual_bin: np.ndarray | None,
    auto_bin: np.ndarray | None,
    erase_bin: np.ndarray | None,
) -> np.ndarray:
    """Recompute the composite binary mask: ``manual | (auto & ~erase)``.

    Matches :mod:`manga_ai_studio.core.mask_planes` line 11 so MAS displays
    and inpaints the exact updated composite after ``--merge``.
    """
    manual_on = (
        manual_bin > 0
        if manual_bin is not None
        else np.zeros((h, w), dtype=bool)
    )
    auto_on = (
        auto_bin > 0
        if auto_bin is not None
        else np.zeros((h, w), dtype=bool)
    )
    if erase_bin is not None:
        auto_on = auto_on & (erase_bin == 0)
    return np.ascontiguousarray(
        np.where(manual_on | auto_on, np.uint8(255), np.uint8(0)),
        dtype=np.uint8,
    )


def _coverage_percent(mask_bin: np.ndarray | None) -> float | None:
    if mask_bin is None or mask_bin.size == 0:
        return None
    return 100.0 * float(np.count_nonzero(mask_bin)) / float(mask_bin.size)


def _decode_png_rgb(png_bytes: bytes) -> np.ndarray:
    with Image.open(BytesIO(png_bytes)) as opened:
        rgb = opened.convert("RGB")
        return np.ascontiguousarray(np.asarray(rgb, dtype=np.uint8))


def _build_fresh_page_entries(
    image_path: Path,
    image_rgb: np.ndarray,
    mask_bin: np.ndarray | None,
    plane: str,
    *,
    base_dir: Path | None = None,
) -> dict[str, bytes]:
    page_state = {
        "boxes": [],
        "image_rgb": image_rgb,
        "mask_bin": mask_bin,
        "geometry_altered": False,
        "original_path": image_path.resolve(),
        "original_sha256": project_io.sha256_file(image_path),
        "manual_binary": (
            mask_bin if (plane == "manual" and mask_bin is not None) else None
        ),
        "auto_binary": (
            mask_bin if (plane == "auto" and mask_bin is not None) else None
        ),
    }
    return project_io.build_page_entries(page_state, base_dir=base_dir)


def import_project(
    images_dir: Path,
    masks_dir: Path,
    output_dir: Path | None = None,
    project_name: str | None = None,
    plane: str = "manual",
    mask_mode: str = "auto",
    threshold: int = 128,
    invert: bool = False,
    resize_masks: bool = False,
    mask_suffixes: Sequence[str] = DEFAULT_MASK_SUFFIXES,
    match_order: bool = False,
    overwrite: bool = False,
    merge: bool = False,
    dry_run: bool = False,
) -> ImportSummary:
    """Import original images and exported masks into a MAS project folder."""
    if plane not in _VALID_PLANES:
        raise ValueError(
            f"Invalid plane {plane!r}; expected one of {_VALID_PLANES}"
        )
    if mask_mode not in _VALID_MASK_MODES:
        raise ValueError(
            f"Invalid mask_mode {mask_mode!r}; expected one of {_VALID_MASK_MODES}"
        )
    if (
        isinstance(threshold, bool)
        or not isinstance(threshold, int)
        or not (1 <= threshold <= 255)
    ):
        raise ValueError(
            f"Threshold must be an integer in 1..255, got {threshold!r}"
        )
    if overwrite and merge:
        raise ValueError("Cannot specify both --overwrite and --merge")

    images_resolved = Path(images_dir).resolve()
    target_dir = (
        Path(output_dir).resolve()
        if output_dir is not None
        else images_resolved / "_mas_project"
    )
    manifest_path = target_dir / "manifest.json"
    manifest_exists = manifest_path.exists()

    if manifest_exists and not (overwrite or merge):
        raise FileExistsError(
            f"Existing MAS project found at '{manifest_path}'. "
            "Pass --overwrite to replace it or --merge to update masks "
            "while preserving existing boxes and untouched planes."
        )

    match_result = match_masks(
        images_dir,
        masks_dir,
        mask_suffixes=mask_suffixes,
        match_order=match_order,
    )

    if merge and manifest_exists:
        existing_manifest = project_io.load_project(manifest_path)
        resolved_name = (
            project_name
            if project_name is not None
            else existing_manifest["name"]
        )
        existing_stems: list[str] = [
            p["name"] for p in existing_manifest["pages"]
        ]
        existing_by_lower: dict[str, str] = {
            s.lower(): s for s in existing_stems
        }

        rebuilt_pages: list[tuple[str, dict[str, bytes]]] = []
        reports: list[PageImportReport] = []
        incoming_stems_lower: set[str] = set()
        new_stems: list[str] = []

        for image_path, mask_path in match_result.pairs:
            raw_stem = image_path.stem
            low = raw_stem.lower()
            incoming_stems_lower.add(low)
            target_stem = existing_by_lower.get(low, raw_stem)
            if low not in existing_by_lower:
                new_stems.append(target_stem)

            existing_mas = target_dir / f"{target_stem}.mas"
            if existing_mas.is_file():
                if mask_path is None:
                    # Leave the existing .mas completely untouched on disk.
                    head_entries = project_io.load_page_file(
                        existing_mas, names=frozenset({"meta.json"})
                    )
                    meta = project_io.parse_page_meta(head_entries)["meta"]
                    existing_w = int(meta["img"]["w"])
                    existing_h = int(meta["img"]["h"])
                    reports.append(
                        PageImportReport(
                            stem=target_stem,
                            image_path=image_path,
                            mask_path=None,
                            image_size=(existing_w, existing_h),
                            mask_mode=None,
                            coverage_pct=None,
                            action="preserved",
                        )
                    )
                    continue

                raw_entries = project_io.load_page_file(existing_mas)
                parsed = project_io.parse_page_entries(raw_entries)
                meta = parsed["meta"]
                existing_rgb = _decode_png_rgb(parsed["image_png"])
                existing_h, existing_w = existing_rgb.shape[:2]

                imported_mask, resolved_mode = decode_mask_image(
                    mask_path,
                    (existing_w, existing_h),
                    mode=mask_mode,
                    threshold=threshold,
                    invert=invert,
                    resize=resize_masks,
                )

                if not dry_run:
                    existing_boxes = [
                        project_io.json_to_pagebox(b)
                        for b in meta.get("boxes", [])
                    ]
                    geometry_altered = bool(meta.get("geometry_altered", False))

                    orig_ref = parsed["original"] or meta.get("original")
                    if isinstance(orig_ref, dict) and orig_ref.get("path"):
                        original_sha256 = str(orig_ref.get("sha256", ""))
                        resolved_orig = project_io.resolve_original(
                            orig_ref["path"],
                            original_sha256,
                            base_dir=target_dir,
                        )
                        if resolved_orig is not None:
                            original_path = resolved_orig
                            merge_base_dir: Path | None = target_dir
                        else:
                            original_path = Path(orig_ref["path"])
                            merge_base_dir = None
                    else:
                        original_path = image_path.resolve()
                        original_sha256 = project_io.sha256_file(image_path)
                        merge_base_dir = target_dir

                    raw_bin = (
                        unpack_binary(
                            parsed["raw_packed"], existing_h, existing_w
                        )
                        if parsed["raw_packed"] is not None
                        else None
                    )
                    auto_bin = (
                        unpack_binary(
                            parsed["auto_packed"], existing_h, existing_w
                        )
                        if parsed["auto_packed"] is not None
                        else None
                    )
                    manual_bin = (
                        unpack_binary(
                            parsed["manual_packed"], existing_h, existing_w
                        )
                        if parsed["manual_packed"] is not None
                        else None
                    )
                    erase_bin = (
                        unpack_binary(
                            parsed["erase_packed"], existing_h, existing_w
                        )
                        if parsed["erase_packed"] is not None
                        else None
                    )

                    if plane == "manual":
                        manual_bin = imported_mask
                    else:
                        auto_bin = imported_mask

                    composite_mask = _compose_mask_planes(
                        existing_h,
                        existing_w,
                        manual_bin=manual_bin,
                        auto_bin=auto_bin,
                        erase_bin=erase_bin,
                    )

                    merged_state = {
                        "boxes": existing_boxes,
                        "image_rgb": existing_rgb,
                        "mask_bin": composite_mask,
                        "geometry_altered": geometry_altered,
                        "original_path": original_path,
                        "original_sha256": original_sha256,
                        "raw_binary": raw_bin,
                        "auto_binary": auto_bin,
                        "manual_binary": manual_bin,
                        "erase_binary": erase_bin,
                    }
                    rebuilt_pages.append(
                        (
                            target_stem,
                            project_io.build_page_entries(
                                merged_state, base_dir=merge_base_dir
                            ),
                        )
                    )

                reports.append(
                    PageImportReport(
                        stem=target_stem,
                        image_path=image_path,
                        mask_path=mask_path,
                        image_size=(existing_w, existing_h),
                        mask_mode=resolved_mode,
                        coverage_pct=_coverage_percent(imported_mask),
                        action="dry-run" if dry_run else "merged",
                    )
                )
            else:
                image_rgb = load_original_rgb(image_path)
                h, w = image_rgb.shape[:2]
                if mask_path is not None:
                    mask_bin, resolved_mode = decode_mask_image(
                        mask_path,
                        (w, h),
                        mode=mask_mode,
                        threshold=threshold,
                        invert=invert,
                        resize=resize_masks,
                    )
                else:
                    mask_bin = None
                    resolved_mode = None

                if not dry_run:
                    rebuilt_pages.append(
                        (
                            target_stem,
                            _build_fresh_page_entries(
                                image_path,
                                image_rgb,
                                mask_bin,
                                plane,
                                base_dir=target_dir,
                            ),
                        )
                    )

                reports.append(
                    PageImportReport(
                        stem=target_stem,
                        image_path=image_path,
                        mask_path=mask_path,
                        image_size=(w, h),
                        mask_mode=resolved_mode,
                        coverage_pct=_coverage_percent(mask_bin),
                        action="dry-run" if dry_run else "added",
                    )
                )

        all_stems = list(existing_stems) + new_stems
        if len(all_stems) > project_io.MAX_PROJECT_PAGES:
            raise ValueError(
                f"Merged project would have {len(all_stems)} pages, exceeding "
                f"the maximum of {project_io.MAX_PROJECT_PAGES}"
            )
        preserved_extra = [
            s for s in existing_stems if s.lower() not in incoming_stems_lower
        ]

        if not dry_run:
            manifest_path = project_io.save_project_incremental(
                target_dir, resolved_name, rebuilt_pages, all_stems
            )

        return ImportSummary(
            output_dir=target_dir,
            manifest_path=manifest_path,
            project_name=resolved_name,
            plane=plane,
            dry_run=dry_run,
            pages=reports,
            unmatched_masks=match_result.unmatched_masks,
            preserved_extra_pages=preserved_extra,
        )

    # Fresh create or --overwrite (or --merge on a not-yet-existing project)
    resolved_name = (
        project_name if project_name is not None else images_resolved.name
    )
    page_files: list[tuple[str, dict[str, bytes]]] = []
    reports = []

    for image_path, mask_path in match_result.pairs:
        stem = image_path.stem
        image_rgb = load_original_rgb(image_path)
        h, w = image_rgb.shape[:2]
        if mask_path is not None:
            mask_bin, resolved_mode = decode_mask_image(
                mask_path,
                (w, h),
                mode=mask_mode,
                threshold=threshold,
                invert=invert,
                resize=resize_masks,
            )
        else:
            mask_bin = None
            resolved_mode = None

        if not dry_run:
            page_files.append(
                (
                    stem,
                    _build_fresh_page_entries(
                        image_path,
                        image_rgb,
                        mask_bin,
                        plane,
                        base_dir=target_dir,
                    ),
                )
            )

        reports.append(
            PageImportReport(
                stem=stem,
                image_path=image_path,
                mask_path=mask_path,
                image_size=(w, h),
                mask_mode=resolved_mode,
                coverage_pct=_coverage_percent(mask_bin),
                action="dry-run" if dry_run else "imported",
            )
        )

    if not dry_run:
        manifest_path = project_io.save_project(
            target_dir, resolved_name, page_files
        )

    return ImportSummary(
        output_dir=target_dir,
        manifest_path=manifest_path,
        project_name=resolved_name,
        plane=plane,
        dry_run=dry_run,
        pages=reports,
        unmatched_masks=match_result.unmatched_masks,
        preserved_extra_pages=[],
    )


def _parse_extra_suffixes(raw_values: list[str] | None) -> tuple[str, ...]:
    suffixes: list[str] = list(DEFAULT_MASK_SUFFIXES)
    seen = {s.lower() for s in suffixes}
    for raw in raw_values or ():
        for part in raw.split(","):
            if part and part.lower() not in seen:
                suffixes.append(part)
                seen.add(part.lower())
    return tuple(suffixes)


def build_arg_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser for ``import_masks``."""
    parser = argparse.ArgumentParser(
        prog="python -m manga_ai_studio.tools.import_masks",
        description=(
            "Import original page images and Photoshop/Affinity exported mask "
            "layers into a Manga AI Studio project (_mas_project/)."
        ),
    )
    parser.add_argument(
        "images",
        type=Path,
        help="Folder containing the original manga page images.",
    )
    parser.add_argument(
        "masks",
        type=Path,
        help=(
            "Folder containing exported mask layers (may be the same folder as "
            "'images' when masks use a suffix such as '_mask')."
        ),
    )
    parser.add_argument(
        "-o",
        "--out",
        type=Path,
        default=None,
        help="Output project folder (default: <images>/_mas_project).",
    )
    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="Project name recorded in manifest.json (default: images folder name).",
    )
    parser.add_argument(
        "--plane",
        choices=_VALID_PLANES,
        default="manual",
        help="Target MAS mask plane (default: manual).",
    )
    parser.add_argument(
        "--mask-mode",
        choices=_VALID_MASK_MODES,
        default="auto",
        help=(
            "How to interpret mask pixels: 'auto' uses alpha when transparency "
            "is present, else luminance (default: auto)."
        ),
    )
    parser.add_argument(
        "--threshold",
        type=int,
        default=128,
        help="Binarization threshold 1..255 (default: 128).",
    )
    parser.add_argument(
        "--invert",
        action="store_true",
        help="Invert foreground/background after thresholding.",
    )
    parser.add_argument(
        "--resize-masks",
        action="store_true",
        help="Resize mismatched mask dimensions to match each page (nearest-neighbor).",
    )
    parser.add_argument(
        "--mask-suffix",
        action="append",
        default=None,
        help=(
            "Extra mask filename suffix(es) to strip when matching stems "
            "(repeatable or comma-separated; appended to default suffixes: "
            "_mask, -mask, ' mask', .mask)."
        ),
    )
    parser.add_argument(
        "--match-order",
        action="store_true",
        help=(
            "Pair naturally-sorted images and masks by position instead of "
            "filename stem (requires equal file counts; two-folder mode only)."
        ),
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing MAS project in the output folder.",
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        help=(
            "Merge masks into an existing MAS project, preserving existing "
            "boxes, images, and untouched mask planes."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate images/masks and print planned matches without writing files.",
    )
    return parser


def _print_summary(summary: ImportSummary, images_dir: Path) -> None:
    mode_tag = " [DRY RUN]" if summary.dry_run else ""
    print(
        f"MAS Mask Import{mode_tag}: project '{summary.project_name}' "
        f"(plane={summary.plane}, pages={len(summary.pages)})"
    )
    for page in summary.pages:
        mask_label = page.mask_path.name if page.mask_path is not None else "(no mask)"
        mode_label = page.mask_mode if page.mask_mode is not None else "-"
        cov_label = (
            f"{page.coverage_pct:5.1f}%"
            if page.coverage_pct is not None
            else "    -"
        )
        w, h = page.image_size
        print(
            f"  {page.image_path.name} <- {mask_label} "
            f"[{w}x{h}, mode={mode_label}, cov={cov_label}, {page.action}]"
        )

    if summary.unmatched_masks:
        names = ", ".join(p.name for p in summary.unmatched_masks)
        print(f"Unmatched masks ({len(summary.unmatched_masks)}): {names}")

    if summary.preserved_extra_pages:
        names = ", ".join(summary.preserved_extra_pages)
        print(
            f"Preserved extra project pages ({len(summary.preserved_extra_pages)}): "
            f"{names}"
        )

    if summary.dry_run:
        print(f"Dry run complete — no files written (target: {summary.manifest_path})")
    else:
        print(f"Wrote MAS project: {summary.manifest_path}")
        if summary.output_dir.parent == Path(images_dir).resolve():
            print(
                f"Open in MAS: File -> Open Folder -> {Path(images_dir).resolve()}"
            )
        else:
            print(
                f"Open in MAS: File -> Open Project... -> {summary.output_dir}"
            )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning process exit code (0 on success, 1 on error)."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    suffixes = _parse_extra_suffixes(args.mask_suffix)

    try:
        summary = import_project(
            args.images,
            args.masks,
            output_dir=args.out,
            project_name=args.name,
            plane=args.plane,
            mask_mode=args.mask_mode,
            threshold=args.threshold,
            invert=args.invert,
            resize_masks=args.resize_masks,
            mask_suffixes=suffixes,
            match_order=args.match_order,
            overwrite=args.overwrite,
            merge=args.merge,
            dry_run=args.dry_run,
        )
    except (
        ValueError,
        FileExistsError,
        FileNotFoundError,
        project_io.ProjectFormatError,
        Image.DecompressionBombError,
        UnidentifiedImageError,
        OSError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_summary(summary, args.images)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
