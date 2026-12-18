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
import logging
import sys
from importlib.metadata import version

import pytest
from fair_metadata_integration.reading import read_crate

from fair_metadata_crates import (CRATE_METADATA_NAME, FIXTURES, FMI_VERSION, INPUT_NAME, LABEL_NAME,
                                  MASK_STORE_NAME, SCENARIOS, STORE_NAME, generate_crate, place_fixture,
                                  stable_metadata)
from test_result_zarr import _identity, _manifest
from test_source_linked_outputs import LabelsOnly, lazy_input
from biomero_shallower.operations import normalize
from biomero_shallower.output_declarations import _crate_folder, declared_label_input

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


def edit_crate(run, edit):
    """Apply ``edit`` to the run's crate graph and return the graph's entities by ID."""
    path = run / CRATE_METADATA_NAME
    metadata = json.loads(path.read_text(encoding='utf-8'))
    edit({entity['@id']: entity for entity in metadata['@graph']}, metadata['@graph'])
    path.write_text(json.dumps(metadata), encoding='utf-8')


@pytest.mark.parametrize('workflow_id, declared', [('wrong', False), (None, True)])
def test_crate_workflow_id_must_match_the_run(tmp_path, workflow_id, declared):
    run = place_fixture(tmp_path, 'label-referenced-input')
    manifest = _manifest(lazy_input(INPUT_NAME))

    def state_workflow_id(entities, graph):
        entities['#run']['biomero:workflowId'] = workflow_id or str(manifest.workflow_id)

    edit_crate(run, state_workflow_id)
    assert (declared_input(run, manifest=manifest) is not None) == declared


def test_label_result_must_be_in_has_part(tmp_path, caplog):
    run = place_fixture(tmp_path, 'label-referenced-input')
    label_id = f'{STORE_NAME}/labels/{LABEL_NAME}/'

    def drop_label_part(entities, graph):
        # rocrate itself rejects an unlinked File or Dataset; another type reaches our check.
        entities['./']['hasPart'].remove({'@id': label_id})
        entities[label_id]['@type'] = 'CreativeWork'

    edit_crate(run, drop_label_part)
    with caplog.at_level(logging.DEBUG, logger='biomero_shallower.output_declarations'):
        assert declared_input(run) is None
    assert "not in the crate's hasPart" in caplog.text


def test_inputs_differing_only_by_extension_are_ambiguous(tmp_path):
    run = place_fixture(tmp_path, 'label-referenced-input')
    converted = lazy_input(STORE_NAME)
    converted = converted.model_copy(update={'ordinal': 1, 'selected_object_id': 2})
    manifest = _manifest(lazy_input(INPUT_NAME), converted)
    assert declared_input(run, manifest=manifest) is None


def test_two_runs_declaring_the_labels_are_ambiguous(tmp_path):
    run = place_fixture(tmp_path, 'label-referenced-input')

    def add_second_run(entities, graph):
        graph.append(dict(entities['#run'], **{'@id': '#run-2'}))

    edit_crate(run, add_second_run)
    assert declared_input(run) is None


@pytest.mark.parametrize('kept', ['localPath', 'name'])
def test_referenced_input_binds_by_local_path_or_name_not_by_id(tmp_path, kept):
    run = place_fixture(tmp_path, 'label-referenced-input')
    path = run / CRATE_METADATA_NAME
    # A second input of the same name gets '#tile.tif-2'; its localPath or name still names it.
    path.write_text(path.read_text(encoding='utf-8').replace('"#tile.tif"', '"#tile.tif-2"'), encoding='utf-8')

    def keep_one_location(entities, graph):
        del entities['#tile.tif-2']['name' if kept == 'localPath' else 'localPath']

    edit_crate(run, keep_one_location)
    assert declared_input(run) is not None


@pytest.mark.skipif(sys.version_info < (3, 12), reason='fair-metadata-integration needs Python 3.12')
def test_regenerated_crates_match_fixtures_and_decisions(tmp_path):
    # The test extra installs it from Python 3.12: a missing package fails here.
    installed = version('fair-metadata-integration')
    assert installed == FMI_VERSION, (
        f'Fixtures come from fair-metadata-integration {FMI_VERSION}; regenerate them for {installed}')
    for scenario in SCENARIOS:
        run = generate_crate(tmp_path / scenario, scenario)
        assert stable_metadata(run / CRATE_METADATA_NAME) == stable_metadata(
            FIXTURES / scenario / CRATE_METADATA_NAME), scenario
        assert_expected_declarations(run, scenario)


def test_crate_folder_is_the_folder_of_the_crate_read_crate_reads(tmp_path):
    # Label ids depend on where the crate is; this must follow read_crate's order.
    store = tmp_path / STORE_NAME
    store.mkdir()
    for folder in (tmp_path, store):
        crate = {'@context': 'https://w3id.org/ro/crate/1.1/context', '@graph': [
            {'@id': CRATE_METADATA_NAME, '@type': 'CreativeWork', 'about': {'@id': './'}},
            {'@id': './', '@type': 'Dataset', 'name': str(folder == store)}]}
        (folder / CRATE_METADATA_NAME).write_text(json.dumps(crate), encoding='utf-8')
    for expected in (tmp_path, store):
        read = read_crate(store).root_dataset['name']
        assert read == str(_crate_folder(store) == store)
        assert _crate_folder(store) == expected
        (expected / CRATE_METADATA_NAME).unlink()
    assert read_crate(store) is None
