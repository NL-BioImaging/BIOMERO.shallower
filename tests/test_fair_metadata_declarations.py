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
"""Label declarations in crates written by fair-metadata-integration bind the run input."""
import json
from importlib.metadata import version

import pytest

from fair_metadata_crates import (CRATE_METADATA_NAME, FIXTURES, FMI_VERSION, INPUT_NAME, LABEL_NAME,
                                  MASK_STORE_NAME, SCENARIOS, STORE_NAME, generate_crate, place_fixture,
                                  stable_metadata)
from test_result_zarr import _identity, _manifest
from test_source_linked_outputs import LabelsOnly, lazy_input
from biomero_shallower.operations import normalize
from biomero_shallower.output_declarations import declared_label_input

LABEL_PATHS = (f'labels/{LABEL_NAME}',)
# The returned store each scenario is checked on, and whether its labels are declared.
EXPECTED = {
    'label-referenced-input': [(STORE_NAME, True)],
    'label-copied-input': [(STORE_NAME, True)],
    'whole-store': [(STORE_NAME, False)],
    'separate-mask': [(STORE_NAME, False), (MASK_STORE_NAME, False)],
}


def declared_input(run, store_name=STORE_NAME, manifest=None):
    manifest = manifest or _manifest(lazy_input(INPUT_NAME))
    return declared_label_input(run / store_name, manifest, manifest.inputs, LABEL_PATHS)


def assert_expected_declarations(run, scenario):
    for store_name, declared in EXPECTED[scenario]:
        bound = declared_input(run, store_name)
        assert (bound is not None) == declared, f'{scenario}: {store_name}'
        if declared:
            assert bound.transfer_artifact == INPUT_NAME


@pytest.mark.parametrize('scenario', sorted(SCENARIOS))
def test_fair_metadata_crate_declares_only_label_outputs(tmp_path, scenario):
    run = place_fixture(tmp_path, scenario)
    assert_expected_declarations(run, scenario)


def test_referenced_input_label_crate_shallows_the_image(tmp_path):
    run = place_fixture(tmp_path, 'label-referenced-input')
    root = run / STORE_NAME
    manifest = _manifest(lazy_input(INPUT_NAME))
    report = normalize(root, manifest, identity_provider=LabelsOnly(_identity()))
    assert report.result == 'normalized'
    assert report.manifest.bindings.images[0].decision_basis == 'ro-crate-output'
    assert not (root / '0').exists()
    assert (root / 'labels/cells/0').is_dir()
    assert (run / 'measurements.csv').is_file()


@pytest.mark.parametrize('workflow_id, declared', [('wrong', False), (None, True)])
def test_crate_workflow_id_must_match_the_run(tmp_path, workflow_id, declared):
    run = place_fixture(tmp_path, 'label-referenced-input')
    manifest = _manifest(lazy_input(INPUT_NAME))
    path = run / CRATE_METADATA_NAME
    metadata = json.loads(path.read_text(encoding='utf-8'))
    action = next(entity for entity in metadata['@graph'] if entity['@id'] == '#run')
    action['biomero:workflowId'] = workflow_id or str(manifest.workflow_id)
    path.write_text(json.dumps(metadata), encoding='utf-8')
    assert (declared_input(run, manifest=manifest) is not None) == declared


def test_referenced_input_binds_by_local_path_not_by_id(tmp_path):
    run = place_fixture(tmp_path, 'label-referenced-input')
    path = run / CRATE_METADATA_NAME
    metadata = json.loads(path.read_text(encoding='utf-8'))
    # A second input of the same name gets '#tile.tif-2'; its localPath still names it.
    for entity in metadata['@graph']:
        for key, value in entity.items():
            if value == {'@id': '#tile.tif'}:
                entity[key] = {'@id': '#tile.tif-2'}
        if entity['@id'] == '#tile.tif':
            entity['@id'] = '#tile.tif-2'
            del entity['name']
    path.write_text(json.dumps(metadata), encoding='utf-8')
    assert declared_input(run) is not None


def test_regenerated_crates_match_fixtures_and_decisions(tmp_path):
    pytest.importorskip('fair_metadata_integration')
    installed = version('fair-metadata-integration')
    assert installed == FMI_VERSION, (
        f'Fixtures come from fair-metadata-integration {FMI_VERSION}; regenerate them for {installed}')
    for scenario in SCENARIOS:
        run = generate_crate(tmp_path / scenario, scenario)
        assert stable_metadata(run / CRATE_METADATA_NAME) == stable_metadata(
            FIXTURES / scenario / CRATE_METADATA_NAME), scenario
        assert_expected_declarations(run, scenario)
