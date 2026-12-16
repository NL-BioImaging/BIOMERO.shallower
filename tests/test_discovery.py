# -*- coding: utf-8 -*-
# Copyright 2026 Torec Luik
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Finding returned stores, their nodes and symlinks without listing chunks."""

import json
import os
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from test_ngff05 import v3_metadata
from test_result_zarr import (
    _input, _make_image, _make_plate, _manifest, _plate_input, _write_json,
)

from biomero_shallower import operations
from biomero_shallower.discovery import discover_ngff_nodes, find_returned_zarr_stores
from biomero_shallower.ngff import PixelIdentityError, is_zarr_array
from biomero_shallower.normalization import (
    _declared_image_dataset_directories, _label_components_by_image,
)
from biomero_shallower.operations import normalize
from biomero_shallower.transaction import rollback_path

PLATE_LABELS = {"A/1/0": ("cells", "nuclei"), "B/1/0": ("cells",)}
EXPECTED_PLATE_NODES = [
    ("A/1/0", "image", None),
    ("A/1/0/labels/cells", "label", "A/1/0"),
    ("A/1/0/labels/nuclei", "label", "A/1/0"),
    ("B/1/0", "image", None),
    ("B/1/0/labels/cells", "label", "B/1/0"),
]
CHUNKS_PER_ARRAY = 200


def _add_nested_chunks(root: Path) -> None:
    """Give every array many nested chunk files, as a large Plate has."""
    for array in [path.parent for path in root.rglob(".zarray")]:
        for index in range(CHUNKS_PER_ARRAY):
            chunk = array / "0" / str(index // 20) / str(index % 20)
            chunk.parent.mkdir(parents=True, exist_ok=True)
            chunk.write_bytes(b"chunk")


def _shard_arrays(root: Path) -> None:
    """Turn every v3 array into a sharded array with shard files under ``c/``."""
    for metadata in root.rglob("zarr.json"):
        doc = json.loads(metadata.read_text())
        if doc.get("node_type") != "array":
            continue
        doc["codecs"] = [{"name": "sharding_indexed", "configuration": {
            "chunk_shape": [1, 1, 4, 4], "codecs": [{"name": "bytes"}],
            "index_codecs": [{"name": "bytes"}, {"name": "crc32c"}]}}]
        metadata.write_text(json.dumps(doc))
        for index in range(CHUNKS_PER_ARRAY):
            shard = metadata.parent / "c" / "0" / "0" / str(index // 20) / str(index % 20)
            shard.parent.mkdir(parents=True, exist_ok=True)
            shard.write_bytes(b"shard")


def _plate(root: Path, layout: str) -> Path:
    """A two-well Plate with three labels in the given Zarr layout."""
    _make_plate(root, PLATE_LABELS)
    if layout == "v2":
        _add_nested_chunks(root)
    else:
        v3_metadata(root)
        if layout == "v3-sharded":
            _shard_arrays(root)
    return root


@pytest.fixture
def listings(monkeypatch):
    """Record every directory listing; ``os.walk`` and ``Path.iterdir`` use these too."""
    listed = []
    real_scandir, real_listdir = os.scandir, os.listdir

    def scandir(path="."):
        listed.append(Path(path))
        return real_scandir(path)

    def listdir(path="."):
        listed.append(Path(path))
        return real_listdir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    monkeypatch.setattr(os, "listdir", listdir)
    return listed


def _array_directories(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_dir() and is_zarr_array(path)]


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("symlinks are not available")


def test_stores_are_outermost_and_rollback_folders_are_not_searched(tmp_path):
    outer = tmp_path / 'results' / 'a.zarr'
    (outer / 'nested.zarr').mkdir(parents=True)
    rollback = rollback_path(tmp_path / 'results' / 'b.zarr', 'token')
    (rollback / 'moved' / 'inner.zarr').mkdir(parents=True)

    assert find_returned_zarr_stores(tmp_path) == (outer,)


@pytest.mark.parametrize("layout", ["v2", "v3", "v3-sharded"])
def test_plate_nodes_come_from_metadata_without_listing_directories(
        tmp_path, listings, layout):
    root = _plate(tmp_path / "plate.zarr", layout)
    listings.clear()

    nodes = discover_ngff_nodes(root)

    assert [(node.node_path, node.role, node.parent_image_node_path)
            for node in nodes] == EXPECTED_PLATE_NODES
    assert listings == []


@pytest.mark.parametrize("layout", ["v2", "v3", "v3-sharded"])
def test_symlink_check_lists_groups_but_never_array_chunks(tmp_path, listings, layout):
    root = _plate(tmp_path / "plate.zarr", layout)
    arrays = _array_directories(root)
    groups = [root, *(path for path in root.rglob("*") if path.is_dir()
                      and not any(path == array or path.is_relative_to(array)
                                  for array in arrays))]
    listings.clear()

    operations._reject_symlinks(root)

    assert sorted(listings) == sorted(groups)
    # Each well row, well, field, labels group and label: chunks add nothing.
    assert len(listings) == 1 + 2 + 2 + 2 + 2 + 3


def test_array_detection_reads_v2_and_v3_metadata(tmp_path):
    v2 = tmp_path / "v2"
    _write_json(v2 / ".zarray", {"zarr_format": 2})
    v3_array, v3_group = tmp_path / "v3-array", tmp_path / "v3-group"
    _write_json(v3_array / "zarr.json", {"zarr_format": 3, "node_type": "array"})
    _write_json(v3_group / "zarr.json", {"zarr_format": 3, "node_type": "group"})
    unreadable = tmp_path / "unreadable"
    unreadable.mkdir()
    (unreadable / "zarr.json").write_text("{")
    plain = tmp_path / "plain"
    plain.mkdir()

    assert [is_zarr_array(path) for path in (v2, v3_array, v3_group, unreadable, plain)] \
        == [True, True, False, False, False]


@pytest.mark.parametrize("link_path", [
    "A/1/0/labels",           # a group directory
    "A/1/0/labels/cells/0",   # an array directory
    "A/1/0/0/.zarray",        # an array's metadata file
    "A/1/0/0/.zattrs",        # an array's attributes file
    "A/1/0/.zattrs",          # a group's metadata file
    "notes.txt",              # an undeclared file
])
def test_symlinks_outside_array_chunks_are_rejected(tmp_path, link_path):
    root = _plate(tmp_path / "plate.zarr", "v2")
    link = root / link_path
    target = tmp_path / "canonical" / link.name
    if link.exists():
        target.parent.mkdir(parents=True)
        link.rename(target)
    else:
        target.parent.mkdir(parents=True)
        target.write_text("canonical")
    _symlink(link, target)

    with pytest.raises(ValueError, match="symlink"):
        normalize(root, _manifest(_input(0)))


def test_v3_array_metadata_symlink_is_rejected_before_it_is_read(tmp_path):
    root = _plate(tmp_path / "plate.zarr", "v3")
    metadata = root / "A/1/0/0/zarr.json"
    target = tmp_path / "canonical.json"
    metadata.rename(target)
    _symlink(metadata, target)

    with pytest.raises(ValueError, match="symlink"):
        operations._reject_symlinks(root)


def _parents_by_path_containment(components, image_nodes):
    """The assignment before #22: the image whose ``labels`` path contains the label."""
    return {
        image.node_path: [
            component for component in components
            if PurePosixPath(component.logical_node_path).is_relative_to(
                PurePosixPath(image.node_path, "labels") if image.node_path != "."
                else PurePosixPath("labels"))
        ]
        for image in image_nodes
    }


@pytest.mark.parametrize("layout", ["image", "v2", "v3", "v3-sharded"])
def test_labels_are_assigned_to_the_declaring_field_as_before(tmp_path, layout):
    root = tmp_path / "result.zarr"
    if layout == "image":
        _make_image(root, labels=("cells", "nuclei"))
    else:
        _plate(root, layout)
    nodes = discover_ngff_nodes(root)
    image_nodes = tuple(node for node in nodes if node.role == "image")
    label_nodes = tuple(node for node in nodes if node.role == "label")
    decision = SimpleNamespace(label_components=tuple(
        SimpleNamespace(logical_node_path=node.node_path) for node in label_nodes))

    assigned = _label_components_by_image(decision, image_nodes, label_nodes)

    assert assigned == _parents_by_path_containment(decision.label_components, image_nodes)
    assert sum(map(len, assigned.values())) == len(label_nodes)


def test_undeclared_label_component_is_a_clear_error(tmp_path):
    root = _plate(tmp_path / "plate.zarr", "v2")
    nodes = discover_ngff_nodes(root)
    image_nodes = tuple(node for node in nodes if node.role == "image")
    label_nodes = tuple(node for node in nodes if node.role == "label")
    undeclared = SimpleNamespace(logical_node_path="B/1/0/labels/nuclei")
    decision = SimpleNamespace(label_components=(undeclared,))

    with pytest.raises(PixelIdentityError,
                       match="Label has no unique parent image: B/1/0/labels/nuclei"):
        _label_components_by_image(decision, image_nodes, label_nodes)


def _canonical_field_linked_below_an_array(tmp_path: Path) -> tuple[Path, Path]:
    """A Plate whose row directory ``A`` holds array metadata, so the symlink
    check does not list it, and whose field ``A/1/0`` links to a canonical image."""
    root = _plate(tmp_path / "plate.zarr", "v2")
    _write_json(root / "A" / ".zarray", {"zarr_format": 2})
    canonical = tmp_path / "canonical" / "0"
    canonical.parent.mkdir()
    (root / "A/1/0").rename(canonical)
    _symlink(root / "A/1/0", canonical)
    return root, canonical


def test_discovery_refuses_a_node_reached_through_a_symlink_below_an_array(tmp_path):
    root, _canonical = _canonical_field_linked_below_an_array(tmp_path)

    with pytest.raises(PixelIdentityError, match="runs through a symlink: A/1/0"):
        discover_ngff_nodes(root)


def test_normalize_never_moves_canonical_arrays_through_a_linked_field(tmp_path):
    root, canonical = _canonical_field_linked_below_an_array(tmp_path)

    report = normalize(root, _manifest(_plate_input()))

    assert report.result == "kept-full"
    assert "runs through a symlink" in report.reason
    assert (canonical / "0" / ".zarray").is_file()
    assert (canonical / "labels" / "cells" / "0" / ".zarray").is_file()


def test_prune_planning_refuses_a_dataset_path_through_a_symlink(tmp_path):
    root = tmp_path / "result.zarr"
    _make_image(root)
    attrs = json.loads((root / ".zattrs").read_text())
    attrs["multiscales"][0]["datasets"] = [{"path": "levels/0"}]
    (root / ".zattrs").write_text(json.dumps(attrs))
    canonical = tmp_path / "canonical-levels"
    canonical.mkdir()
    (root / "0").rename(canonical / "0")
    _symlink(root / "levels", canonical)

    with pytest.raises(PixelIdentityError, match="runs through a symlink: levels/0"):
        _declared_image_dataset_directories(root, ".")
