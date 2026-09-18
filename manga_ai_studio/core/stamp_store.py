"""``stamp_store`` — persistence for the reusable SFX/text stamp library
(quick-260917-x3j Task 1).

A *stamp* is a named ``(text, style)`` pair: the focus text of a saved box
(translation preferred, else recognized — the ``current_focus_text`` rule)
plus a verbatim ``TextStyle.to_dict()`` projection. Box GEOMETRY is never
part of a stamp — a dropped stamp creates a fresh box at the drop point.

Two files use this module:

- the GLOBAL library at ``~/.manga_ai_studio/stamps.json``
  (:func:`global_stamps_path`);
- the PROJECT library at ``stamps.json`` — a sibling of ``manifest.json``
  (the path is chosen by the caller, typically
  ``project_dir / STAMPS_FILENAME``).

Design contracts:

- **Qt-free, stdlib-only** (headless-testable like ``core/text_style.py``);
  the ONLY project import is ``project_io._atomic_write_bytes`` so every
  write is atomic (same-directory temp file + ``os.replace``) and
  parent-directory creating — its ``mkdir(parents=True)`` covers both the
  uncreated ``~/.manga_ai_studio`` and uncreated project dirs.
- **Load never raises** (the ``_recent_projects`` stale-entry precedent):
  a missing file is ``[]``; malformed JSON / wrong top-level shape / a
  NEWER schema version degrade to ``[]`` with a loguru warning; a bad
  ENTRY (non-dict, missing name/text, empty text) is skipped individually
  while the good ones load. Stamps are convenience data — a corrupt file
  must never abort app start or a project open.
- **Save rejects empty text** with ``ValueError`` (the GUI catches and
  surfaces a transient status): rejection is a SAVE-time rule — the
  tolerant loader must never crash on a hand-edited file that contains one.

The style dict inside a :class:`Stamp` is by contract a FRESH projection
from ``TextStyle.to_dict()`` (which already copies its nested effect
dicts) — a stamp can never alias a live box's style.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from manga_ai_studio.core.project_io import _atomic_write_bytes

#: The schema version written by :func:`save_stamps`. A file carrying a
#: NEWER version is treated as unreadable ([] + warning) — the same
#: forward-version guard the ``.mas`` container uses (load_page_file).
STAMPS_SCHEMA_VERSION = 1

#: The sibling filename next to ``manifest.json`` (project library).
STAMPS_FILENAME = "stamps.json"


def global_stamps_path() -> Path:
    """The global stamp library path: ``~/.manga_ai_studio/stamps.json``."""
    return Path.home() / ".manga_ai_studio" / STAMPS_FILENAME


@dataclass
class Stamp:
    """One reusable stamp: a display ``name`` + ``text`` + its style.

    ``style`` is a verbatim ``TextStyle.to_dict()`` projection — a fresh
    dict by contract (``to_dict`` copies the nested effect dicts), so this
    dataclass can never alias a live box's ``TextStyle`` state. Downstream
    consumers rebuild the style via ``TextStyle.from_dict`` (the V5
    boundary — clamps, type checks, unknown keys ignored), never by
    trusting the dict.
    """

    name: str
    text: str
    style: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """The serialization projection: a FRESH outer dict each call.

        ``style`` is copied again here so mutating the returned projection
        can never reach the stamp's stored dict (the caller-held ``style``
        argument at construction is already a fresh ``to_dict()``
        projection — belt-and-suspenders at both boundaries).
        """
        return {"name": str(self.name), "text": str(self.text), "style": dict(self.style)}

    @classmethod
    def from_dict(cls, d: object) -> "Stamp | None":
        """Build a Stamp from an untrusted dict — TOLERANT, never raises.

        - non-dict -> ``None`` (the caller skips it);
        - ``name`` / ``text`` coerced via ``str(...)`` (missing keys
          become ``""``);
        - empty TEXT is NOT rejected here — rejection is a SAVE-time rule;
          the loader skips empty-text stamps so a hand-edited file can
          never crash the gallery;
        - ``style`` kept as-is when it is a dict, else ``{}``
          (``TextStyle.from_dict`` turns that into defaults downstream);
        - unknown keys ignored (forward-compatible additive shape).
        """
        if not isinstance(d, dict):
            return None
        style = d.get("style")
        if not isinstance(style, dict):
            style = {}
        return cls(
            name=str(d.get("name", "")),
            text=str(d.get("text", "")),
            style=style,
        )


def load_stamps(path: Path) -> list[Stamp]:
    """Load stamps from ``path`` — tolerant, never raises.

    Returns ``[]`` when the file is missing, unreadable, malformed JSON,
    not the expected ``{"version": int, "stamps": [...]}`` shape, or
    carries a NEWER schema version (each with a loguru warning). Bad
    entries (non-dicts, empty-text stamps) are skipped individually while
    the good ones load (partial-skip).
    """
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError as exc:
        logger.warning(f"Could not read stamps file {path}: {exc}")
        return []

    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning(f"Ignoring corrupt stamps file {path}: {exc}")
        return []

    if not isinstance(data, dict):
        logger.warning(f"Ignoring stamps file {path}: not a JSON object")
        return []

    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        logger.warning(f"Ignoring stamps file {path}: missing/invalid version")
        return []
    if version > STAMPS_SCHEMA_VERSION:
        logger.warning(
            f"Ignoring stamps file {path}: schema version {version} is newer "
            f"than the supported {STAMPS_SCHEMA_VERSION}"
        )
        return []

    entries = data.get("stamps")
    if not isinstance(entries, list):
        logger.warning(f"Ignoring stamps file {path}: 'stamps' is not a list")
        return []

    stamps: list[Stamp] = []
    for i, entry in enumerate(entries):
        stamp = Stamp.from_dict(entry)
        if stamp is None:
            logger.warning(f"Skipped non-object stamp entry #{i} in {path}")
            continue
        if not stamp.text.strip():
            # Empty text is legal to STORE nowhere — a save rejects it — but
            # a hand-edited file may carry one; skip, never crash the gallery.
            logger.warning(f"Skipped empty-text stamp entry #{i} in {path}")
            continue
        stamps.append(stamp)
    return stamps


def save_stamps(path: Path, stamps: list[Stamp]) -> None:
    """Write ``stamps`` to ``path`` atomically (temp file + ``os.replace``).

    Payload shape ``{"version": STAMPS_SCHEMA_VERSION, "stamps": [...]}``,
    UTF-8 JSON with ``ensure_ascii=False, indent=2`` (the manifest D-04
    spelling — non-ASCII stamp names/texts round-trip literally). Any
    stamp with empty/whitespace text raises ``ValueError`` BEFORE any
    bytes are written (the GUI catches and toasts; nothing lands on disk).
    The write goes through ``project_io._atomic_write_bytes`` — its
    parent-mkdir covers ``~/.manga_ai_studio`` and uncreated project dirs.

    NOTE: this file extends the D-02 owned-files family — the ONLY files
    the app ever writes are ``manifest.json``, ``*.mas`` page containers,
    and now ``stamps.json`` (plus the QSettings/profile INI machinery).
    """
    for stamp in stamps:
        if not stamp.text.strip():
            raise ValueError(
                f"Stamp '{stamp.name or '<unnamed>'}' has empty text — "
                "empty-text stamps are rejected at save time"
            )
    payload = {
        "version": STAMPS_SCHEMA_VERSION,
        "stamps": [s.to_dict() for s in stamps],
    }
    _atomic_write_bytes(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
    )
