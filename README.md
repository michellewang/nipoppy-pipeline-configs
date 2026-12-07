# nipoppy-pipeline-configs

This repository contains default configurations for pipelines used by the Neurodatascience-ORIGAMI lab.

Each pipeline is a folder `pipelines/<type>/<name>-<version>/` that can be installed with `nipoppy pipeline install`.
The pipelines are published on Zenodo, and `zenodo_ids.json` lists the Zenodo record of each one.

## Checks

Pull requests are checked with [nipoppy-pipeline-tools](https://github.com/nipoppy/pipeline-tools) (`.github/workflows/validate.yml`).
It validates the files with Nipoppy, checks the lab's conventions and safety rules, and renders every step's command line in a temporary study.
Its settings are in `.nipoppy-pipeline-tools/`:

- `policy.yml`: the container registries pipelines may use, and how strict the checks are.
- `setup.yml`: the values of the pipelines' variables, and the test data for end-to-end runs.

To run the checks locally:

```console
pip install "nipoppy-pipeline-tools @ git+https://github.com/nipoppy/pipeline-tools@v0.4.0"
nipoppy-pipeline-tools check pipelines/processing/mriqc-24.0.2
```

`tests/pipelines/` holds the checks that nipoppy-pipeline-tools doesn't do: running each processing pipeline's tracker.
`tests/scripts/` tests the scripts that add new pipeline versions.

## Publishing

Uploads to Zenodo can't be undone.

**New versions of published pipelines** are uploaded by the `Publish to Zenodo` workflow (`.github/workflows/publish.yml`) when a pull request is merged.
It publishes every changed pipeline that has a record in `zenodo_ids.json`, after a maintainer approves the run.

**New pipelines** are published by a maintainer from their own computer, with their own Zenodo token, after the pull request is merged:

```console
git switch main && git pull
nipoppy-pipeline-tools publish pipelines/processing/mriqc-24.0.2 --zenodo-token-file <token file>
```

It runs the checks again, creates the record, and asks the communities in `.nipoppy-pipeline-tools/setup.yml` to include it.

`zenodo_ids.json` isn't edited by hand: the `Pull from the mirror` workflow (`.github/workflows/pull.yml`) adds new records and brings in changes made on Zenodo.

## End-to-end runs

The `End-to-end` workflow (`.github/workflows/e2e.yml`) runs pipelines on test data on the lab's runner VM.
Start it by hand with the pipeline folders to run.
