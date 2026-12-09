# nipoppy-pipeline-configs

This repository contains Nipoppy pipeline configurations maintained by the `neurodatascience` GitHub organization.

Each pipeline is a folder `pipelines/<type>/<name>-<version>/` that can be installed with `nipoppy pipeline install`.
The pipelines are published on Zenodo, and information about the Zenodo records can be found in `zenodo_ids.json`.

## Checks

Pull requests are checked with [nipoppy-pipeline-tools](https://github.com/nipoppy/pipeline-tools) (`.github/workflows/validate.yml`).
Its settings are in `.nipoppy-pipeline-tools/`.

To run the checks locally:

```console
uv sync --group pipeline-tools
uv run nipoppy-pipeline-tools check pipelines/processing/mriqc-24.0.2
```

Additional tests for pipelines and repo scripts are in `tests`.
To run them:

```console
uv sync --group test
uv run pytest tests
```

## Publishing

**New versions of existing pipelines** are uploaded by the `Publish to Zenodo` workflow (`.github/workflows/publish.yml`) when a pull request is merged.
It publishes every changed pipeline that has a record in `zenodo_ids.json`.

**New pipelines** should be published by a maintainer from their own computer, with their own Zenodo token, after the pull request is merged:

```console
git switch main
git pull
uv sync --group pipeline-tools
uv run nipoppy-pipeline-tools publish <PATH_TO_PIPELINE> --zenodo-token-file <TOKEN_FILE>
```

The above command will make a community inclusion request to the `neurodatascience` community on Zenodo.

`zenodo_ids.json` should not be edited by hand: this is handled by the `Pull from the mirror` workflow (`.github/workflows/pull.yml`).

## End-to-end runs

The `End-to-end` workflow (`.github/workflows/e2e.yml`) runs pipelines on test data on a self-hosted GitHub runner.
It can be started by hand or by applying the `run-e2e` label to PRs.
