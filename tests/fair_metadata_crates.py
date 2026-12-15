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
"""Run crates as fair-metadata-integration writes them, the RO-Crate writer of BIOMERO workflows.

The committed fixtures in ``fixtures/fair-metadata-integration/`` were
generated with fair-metadata-integration ``FMI_VERSION`` (installed by the
``test`` extra) from the repository root:

    python tests/fair_metadata_crates.py tests/fixtures/fair-metadata-integration

Each scenario directory keeps only the run's ``ro-crate-metadata.json``;
``place_fixture`` rebuilds the store layout it describes around it.
"""
import json
import shutil
import sys
import warnings
from pathlib import Path

from test_result_zarr import _make_image

FMI_VERSION = '0.16.0'
FIXTURES = Path(__file__).parent / 'fixtures' / 'fair-metadata-integration'
CRATE_METADATA_NAME = 'ro-crate-metadata.json'
INPUT_NAME = 'tile.tif'
STORE_NAME = 'tile.ome.zarr'
MASK_STORE_NAME = 'tile_mask.ome.zarr'
LABEL_NAME = 'cells'
# Values that differ between runs or platforms (time, line endings).
VOLATILE_KEYS = {'datePublished', 'contentSize'}

# Scenario: the outputs the run declares, relative to its folder, and whether
# its input is copied into the crate instead of referenced by localPath.
SCENARIOS = {
    # fair-segmentation: label-level result in the input's store, input referenced.
    'label-referenced-input': ([f'{STORE_NAME}/labels/{LABEL_NAME}', 'measurements.csv'], False),
    'label-copied-input': ([f'{STORE_NAME}/labels/{LABEL_NAME}'], True),
    # The whole store is derived data, also when its labels are listed too.
    'whole-store': ([STORE_NAME, f'{STORE_NAME}/labels/{LABEL_NAME}'], False),
    # Workflow template: the mask is a separate store, not labels of the input.
    'separate-mask': ([MASK_STORE_NAME], False),
}


def make_run_layout(base: Path) -> Path:
    """Write the input outside the run folder and the returned stores in it; return the run folder."""
    (base / 'input').mkdir(parents=True, exist_ok=True)
    (base / 'input' / INPUT_NAME).write_bytes(b'II*\0')
    run = base / 'run'
    _make_image(run / STORE_NAME, labels=(LABEL_NAME,))
    _make_image(run / MASK_STORE_NAME)
    (run / 'measurements.csv').write_text('label,area\n1,42\n')
    return run


def place_fixture(base: Path, scenario: str, fixtures: Path = FIXTURES) -> Path:
    """Rebuild the run layout with a scenario's crate; return the run folder."""
    run = make_run_layout(base)
    shutil.copyfile(fixtures / scenario / CRATE_METADATA_NAME, run / CRATE_METADATA_NAME)
    return run


def generate_crate(base: Path, scenario: str) -> Path:
    """Write a scenario's crate with fair-metadata-integration; return the run folder."""
    from fair_metadata_integration import (WORKFLOW_CONFIG_NAME, bilayers_config, bilayers_format,
                                           create_ro_crate, image_entry, write_bilayers_config,
                                           write_parameters)
    outputs, copy_inputs = SCENARIOS[scenario]
    run = make_run_layout(base)
    input_path = base / 'input' / INPUT_NAME
    values = {'diameter': 30}
    config = bilayers_config(
        'segmentation', values,
        inputs=[image_entry('input_image', formats=[bilayers_format(str(input_path))])],
        outputs=[image_entry('labels', formats=['omezarr'], section='outputs')],
        citations=[{'name': 'Example segmentation', 'doi': '10.5281/zenodo.0000000', 'license': 'MIT'}],
        docker_image={'org': 'example', 'name': 'segmentation', 'tag': '1.0', 'platform': 'linux/amd64'},
        cli_command='python segment.py')
    config_path = write_bilayers_config(str(run / WORKFLOW_CONFIG_NAME), config)
    parameters_path = write_parameters(str(run), values)
    with warnings.catch_warnings():
        # The stores' own files are not described one by one; that is expected.
        warnings.simplefilter('ignore', UserWarning)
        create_ro_crate(str(run), config_path, [str(input_path)],
                        output_paths=[str(run / output) for output in outputs],
                        parameters=parameters_path, copy_inputs=copy_inputs,
                        gen_preview=False, find_record=False,
                        run_name=f'segmentation of {INPUT_NAME}')
    return run


def stable_metadata(path: Path) -> dict:
    """Return crate metadata without the values that differ between runs."""
    metadata = json.loads(path.read_text(encoding='utf-8'))
    for entity in metadata['@graph']:
        for key in VOLATILE_KEYS:
            entity.pop(key, None)
    return metadata


def write_fixtures(destination: Path) -> None:
    """Generate every scenario's crate metadata into ``destination``."""
    for scenario in SCENARIOS:
        work = destination / f'.{scenario}-work'
        run = generate_crate(work, scenario)
        (destination / scenario).mkdir(parents=True, exist_ok=True)
        # Committed with LF line endings, whichever platform generated them.
        metadata = (run / CRATE_METADATA_NAME).read_text(encoding='utf-8')
        (destination / scenario / CRATE_METADATA_NAME).write_text(metadata, encoding='utf-8', newline='\n')
        shutil.rmtree(work)


if __name__ == '__main__':
    write_fixtures(Path(sys.argv[1]))
