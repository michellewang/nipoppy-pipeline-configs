# qsiprep 0.23.0

Nipoppy configuration files for the `qsiprep` 0.23.0 processing pipeline.

## How to report issues/bugs

- **Issue with configuration files**: open an issue in [nipoppy-pipeline-configs](https://github.com/neurodatascience/nipoppy-pipeline-configs/issues) and mention `qsiprep 0.23.0`.
- **Issue with the pipeline itself**: report it to the upstream [QSIPrep project](https://github.com/PennLINC/qsiprep/issues).

## Changelog

This changelog only covers changes to the configuration files in this bundle. For changes to the pipeline software, see the [upstream release notes](https://github.com/PennLINC/qsiprep/releases).

### v6

- Add README file ([#73](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/73)).

### [v5](https://doi.org/10.5281/zenodo.24729444)

- Remove default values from all descriptors ([#59](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/59)).

### [v4](https://doi.org/10.5281/zenodo.21929451)

- Add/update `SCHEMA_VERSION` field ([#57](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/57)).
- Use `"BIND_PATHS"` instead of `--bind` in `"ARGS"` ([#41](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/41)).

### [v3](https://doi.org/10.5281/zenodo.16876794)

- Drop Nipoppy-specific placeholders in Boutiques descriptors ([#21](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/21)).

### [v2](https://doi.org/10.5281/zenodo.15427837)

- Use glob `.*` instead of specific extension for `from-orig_to-T1w_mode-image_xfm` ([#14](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/14)).
- Rename `tracker_config.json` -> `tracker.json` ([#13](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/13)).
- Add HPC config files ([#10](https://github.com/neurodatascience/nipoppy-pipeline-configs/pull/10)).

### [v1](https://doi.org/10.5281/zenodo.15306685)

- Initial configuration added ([e81fa4da](https://github.com/neurodatascience/nipoppy-pipeline-configs/commit/e81fa4da)).
