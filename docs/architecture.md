# Architecture, transactions, and recovery

`biomero-schema` owns only portable contracts. `biomero-shallower` owns NGFF
discovery, ISCC-BIO filesystem identity and transactional shallowing.
`biomero-importer.utils.result_zarr` exports the shared implementation for
existing callers; its identity subclass keeps the OMERO reader adapter in the
importer. Registration planning and managed-source resolution retain their
established semantics.

`biomero` acquires a versioned SIF through its image runner and starts a CPU job.
`biomero-scripts` selects the stage only when shallow storage and compatible
importer capabilities are enabled. Within that enabled feature, remote
shallowing is preferred unless the administrator selects the local path
with `BIOMERO_REMOTE_SHALLOW_ZARR=false`. It runs before ZIP creation. The
import order carries receipts read from completed event-sourced shallower
tasks, rather than trusting a batch file found in a workflow archive.

## Transaction

1. Acquire a kernel file lock for the returned store; recover any earlier intent.
2. Resolve input markers or artifact names and compare the returned root format
   with the canonical snapshot. If no compatible source remains, retain the full
   result without field discovery or pixel hashing. Otherwise discover nodes
   from the declared metadata (plate wells, well images, `labels` lists),
   never by listing directories, so discovery scales with images and labels
   rather than chunk files. Then choose run-bound output interpretation, the
   independent workflow policy, or selected-resolution pixel comparison with
   semantic guards. Only comparison reads original pixels; label handling
   remains independent.
3. Save original image attributes and every planned move in a durable sibling
   `.STORE.biomero-prune-TOKEN/journal.json` before moving arrays.
4. Move duplicate image arrays and inherited label trees into that sibling
   journal on the same filesystem. Retained trees are never copied.
5. Write shallow metadata and the operation report, and validate the complete
   reference inventory and retained label structure.
6. Persist the committed journal state, then unlink the arrays replaced by
   source references under the recorded decision basis.

An exception before commit restores arrays and original attributes. A killed
process leaves durable intent: on resume, uncommitted intent is rolled back;
committed intent only finishes cleanup.

Cleanup order is a safety property. Every journal write is atomic (stage as
`journal.json.tmp`, fsync, rename, sync the directory). Cleanup deletes the
rollback folder's arrays first, syncs the folder, and removes `journal.json`
last, then the folder itself. A kill at any step therefore leaves either a
journal that `recover` completes, or a folder that holds only an unfinished
journal write and is removed as empty. `remove_rollback` refuses a folder whose
journal is uncommitted; those arrays go back through `recover`. Recovery after
a rollback restores the arrays, then the saved attributes, then deletes the
shallow manifest and report. A valid committed report can be reused
without generating identities again. The canonical store is never mutated or
mounted by the Slurm helper. A returned store containing a symlink is
rejected before evaluation. The check lists every group and other directory
and checks each array directory and its metadata files, but does not list an
array's chunks or shards: a large Plate has hundreds of thousands of them, the
transaction only renames whole array directories, and cleanup does not follow
links. Discovery and prune planning refuse any declared node or dataset path
that runs through a symlink, which covers nodes below an array directory.

The completed workflow must have stopped writing its output before this stage.
POSIX locks, atomic rename, and fsync on the mounted filesystem are required.
The helper does not claim durability on filesystems that ignore these primitives.
Never remove a prune journal to free space: it may contain the only remaining
copy of a pre-commit array.

A shallow result is deliberately not a valid OME-Zarr until it is
reconstructed: the duplicate arrays and the `multiscales` metadata are removed,
so generic readers fail instead of showing pixels. Keeping the metadata and
dropping only the chunk files would pass validators, but readers would silently
return blank images and a shallow result could be treated as a canonical input.
That variant is deferred to the RFC-8 work in
[BIOMERO.shallower#36](https://github.com/NL-BioImaging/BIOMERO.shallower/issues/36).
See [Why BIOMERO shallows results](https://nl-bioimaging.github.io/NL-BIOMERO/master/developer/biomero-shallow-zarr.html#why-biomero-shallows-results)
for the rationale.

## Slurm events and detached resume

The `_SLURM_Remote_Shallower` task records its configured image/version and
input directory. TaskCreated/TaskAdded/TaskStarted precede submission;
JobIdAdded is saved immediately after the remote submission ledger returns.
TaskCompleted stores the validated batch report. Workflow progress projections
ignore this internal task; analytics still retain its provenance.

The remote submission ledger sits outside archived output under
`.biomero-shallower/TASK/`. `flock` serializes submission. A saved job ID is
adopted. An intent without an ID is reconciled through the unique task job name
in `sacct`; an empty or ambiguous accounting result blocks retrieval rather
than submitting another job. Retry once accounting is available. Operators can
reconcile a proven job ID into the ledger if accounting retention has expired.

A valid batch report is adopted even if the orchestration process died before
recording TaskCompleted. A failed helper launches a CPU recovery job with the
same image: interrupted stores roll back and completed stores retain receipts.
Only after recovery completes can the mixed full/shallow output be archived.
Unresolved submission, unknown scheduler state, or failed rollback preserves
the output and stops retrieval for safe operator recovery.

Image acquisition failures precede all result mutation and safely fall back to
the existing full-result transfer. The only supported policy is `keep-full`;
there is no new strict scientific-result policy.

## Trust and portability

Managed storage root IDs, relative paths, generations, and canonical pixel
identities travel unchanged from workflow input tracking. OMERO-side registration
resolves them using its authoritative local storage mappings. Slurm paths are
only operational job parameters, never portable source references.

The importer requires administrator enablement and matching configured image
and package versions. It checks the receipt's report SHA-256, canonical snapshot,
task/job, manifest equality, reference membership, and retained structure. User
renaming after transfer can bind through the unchanged report checksum. It does
not hash pixel chunks again. SHA-256 here binds small metadata; it is not a
cryptographic signature or a pixel integrity scan.

This assumes trusted BIOMERO orchestration, its event store and import-order
writers, configured container images, and the Slurm account/filesystem. Workflows
must not forge reserved `.biomero-*` metadata. It is not an attestation protocol
against a malicious workflow sharing that account. Deployments requiring that
threat model need isolated ownership and signed receipts before enabling it.

The report formats and receipt compatibility rules are documented in
[BIOMERO Schema](https://nl-bioimaging.github.io/biomero-schema/remote-shallower-contracts/).
For deployment flags and image initialization, use the
[NL-BIOMERO administration guide](https://nl-bioimaging.github.io/NL-BIOMERO/master/sysadmin/remote-shallower.html).

The archive extension point is after shallower completion and before
`zip_data_on_slurm_server`; a later archive adapter can replace ZIP independently.

## Adding a contract adapter

Add versioned models to `biomero-schema`, then a filesystem adapter with parity,
rollback, and import-validation tests. Dispatch it from `operations.ADAPTERS`
and expose its version in the CLI. Contract 1 selects the NGFF 0.4 / Zarr v2 or
NGFF 0.5 / Zarr v3 adapter from the returned store's metadata. The
[schema contract documentation](https://nl-bioimaging.github.io/biomero-schema/zarr-contracts/#rfc-8-draft-projection-boundary)
explains why its portable graph is not currently written as RFC-8 metadata.

The v3 adapter updates `zarr.json` while preserving its envelope and unrelated
attributes. Array directories, including encoded shards, use the same move,
journal, rollback and commit mechanism as v2. Reconstruction keeps the
canonical format and creates the matching labels-group metadata. It does not
convert existing v2 stores. V2-only callers can retain the
`read_zarr_v2_semantic_guard` API; v3-capable callers use
`read_zarr_semantic_guard` and record its actual interchange profile.

Stores with consolidated v3 metadata, unsupported NGFF versions, mixed-format
image/label trees, or a different canonical format remain full. Rewriting
consolidated metadata and converting retained components across formats are
outside this adapter's scope.

For renamed results without an input marker or matching artifact name, identity
matching considers only canonical inputs of the same format. An explicit marker
or artifact binding to a different format retains the full result, even when
another compatible input exists. Ambiguous artifact names still retain full
results. These checks skip equality work; ordinary safety checks, transfer and
import still run.

## Prerelease schema-1 migration

Schema-1 shallow stores are upgraded only through the explicit one-time
command; normal readers do not silently reinterpret them:

```sh
biomero-shallower migrate-v1 --returned-zarr /results/result.ome.zarr
```

The migration validates the complete old manifest, creates deterministic graph
node IDs, separates graph nodes from storage bindings, rewrites the embedded
operation report and image-node metadata, and keeps an adjacent rollback copy.
It rejects older manifests that lack the label-component identities required
by schema 2. Because the report checksum changes, migrate only settled data,
not an artifact covered by an in-flight remote receipt.

The filesystem-only command intentionally has no OMERO dependency. Complete
BIOMERO deployments provide the administrator script **BIOMERO Migrate Shallow
Storage**, which discovers schema-1 MapAnnotations, validates their storage
targets, upgrades each store once, and updates all linked OMERO projections.
It defaults to a dry run and writes recovery snapshots when applied.

## Python API

These filesystem interfaces are shared with BIOMERO.importer. They do not
accept OMERO connections.

::: biomero_shallower.operations
    options:
      members:
        - normalize
        - validate_report

The importer decides after a failed prune whether it had committed, and how to
classify a keep-full reason, with these helpers instead of reading the journal
layout itself:

::: biomero_shallower.transaction
    options:
      members:
        - PruneJournal
        - pending_prune_journals
        - prune_was_committed
        - recover
        - remove_rollback

::: biomero_shallower.evaluation
    options:
      members:
        - ReturnedZarrDecision
        - is_failure_reason
