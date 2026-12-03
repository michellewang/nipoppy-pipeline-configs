# fs_stats 0.2.1

Nipoppy configuration files for the `fs_stats` 0.2.1 extraction pipeline.

FreeSurfer aseg/aparc stats (and QC metrics) extractor.

## How to report issues/bugs

- **Issue with configuration files or the pipeline itself**: open an issue in [nipoppy-pipeline-configs](https://github.com/neurodatascience/nipoppy-pipeline-configs/issues) and mention `fs_stats 0.2.1`.

## Changelog

This changelog only covers changes to the configuration files in this bundle.

### v7

- Add README file ([#73](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/73)).

### [v6](https://doi.org/10.5281/zenodo.24729319)

- Remove default values from all descriptors ([#59](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/59)).
- Add/update `SCHEMA_VERSION` field ([#57](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/57)).
- Use `"BIND_PATHS"` instead of `--bind` in `"ARGS"` ([#41](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/41)).

### [v5](https://doi.org/10.5281/zenodo.21929418)

- No configuration changes.

### [v4](https://doi.org/10.5281/zenodo.18157215)

- Fix script-based (containerless) pipelines expecting scripts to be executable ([#36](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/36)).

### [v3](https://doi.org/10.5281/zenodo.16876801)

- No configuration changes.

### [v2](https://doi.org/10.5281/zenodo.15427856)

- Fix `script_path` for `fs_stats` and `static_FC` ([#11](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/11)).
- Add HPC config files ([#10](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/10)).

### [v1](https://doi.org/10.5281/zenodo.15306665)

- Initial configuration added ([e81fa4da](https://github.com/neurodatascience/nipoppy-pipeline-configs/commit/e81fa4da)).
