# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`georest` is a small FMI library and set of CLI scripts that drive GeoServer's REST API (through `geoserver-restconfig`'s `Catalog`) to create ImageMosaic layers and to add or remove granules (image files) in them. Raw `requests` calls handle the S3/COG path, which `Catalog` does not cover.

## Commands

```bash
# Dev install (CI uses conda-forge deps from continuous_integration/environment.yaml, then this)
pip install --no-deps -e .
# Optional extras: posttroll (posttroll, pyzmq) and s3 (requests)

# Run all tests (as CI does, Python 3.9–3.11)
pytest --cov=georest georest/tests

# Run a single test
pytest georest/tests/test_geoserver.py::test_create_workspace

# Lint (pre-commit: flake8 with docstrings/bugbear plugins, plus isort). Max line length is 120.
pre-commit run --all-files
```

hatch-vcs takes the version from git and writes it to `georest/version.py`, which is generated and should not be committed.

## Architecture

- **`georest/__init__.py`** holds all GeoServer interaction: layer creation (`create_layers`, `create_s3_layers`), granule add and delete (`add_file_to_mosaic`, `delete_file_from_mosaic`), and age-based cleanup (`delete_old_files_from_mosaics_and_fs`).
- **`georest/utils.py`** holds config loading, path translation, property-file and zip generation, WKT `.prj` writing, the duplicate-granule check (`file_in_granules`), and the Posttroll daemon loop (`run_posttroll_adder`). It does `import georest` and calls functions as `georest.<fn>`, so the two modules depend on each other. This is also why tests patch targets such as `georest.utils.georest` or `georest.add_granule`.
- **Entrypoint modules** (`granule_add.py`, `layers_create.py`, `posttroll_adder.py`, etc.) are thin `run()` wrappers. Each reads `sys.argv[1]` as a YAML config, optionally applies `log_config` through `logging.config.dictConfig`, and calls one library function. The console-script names in `pyproject.toml` keep the `.py` suffix (e.g. `add_granule.py`, `create_layers.py`) for backward compatibility. When you add a new script, register it under `[project.scripts]`.

### Key concepts that span files

- **Config dict everywhere**: every function receives the parsed YAML `config`. `read_config` fills in `user`, `passwd` and `host` from `GEOSERVER_USER`, `GEOSERVER_PASSWORD` and `GEOSERVER_HOST` (defaulting to admin/geoserver/localhost). The annotated examples in `examples/*.yaml` are the reference for config keys.
- **Two views of the filesystem**: `exposed_base_dir` is the data path as this script's host sees it, and `geoserver_target_dir` is the same data as the GeoServer host sees it. `convert_file_path` translates between them (`inverse=True` goes GeoServer → local), with `keep_subpath` controlling whether subdirectories are kept.
- **Layer and store naming**: a store or layer name comes from a filename by parsing it with the trollsift `file_pattern`. Then either `layer_id` (a key into a `layers` dict) or `layer_name_template` (trollsift compose) produces the name; see `_get_store_name_from_filename`. For layer creation, the name is composed from `name` or `layer_pattern`, with `common_items` merged with the per-layer config (`_collect_layer_metadata`). The same metadata fills `{placeholders}` in abstract text files.
- **Layer creation flow**: `.properties` files built from `config["properties"]` are zipped and uploaded to create the ImageMosaic store. Then metadata is added: dimensions, title/abstract/keywords, cache age, projection policy and style. Finally the prototype `files` granules are deleted from the mosaic index (the files stay on disk). Existing layers are never overwritten.
- **posix vs s3**: `filesystem` (`posix` by default, or `s3`) selects either `Catalog.add_granule` plus optional WKT writing, or `add_s3_granule` (an HTTP POST of the image URL to `remote.imagemosaic`). S3 layer creation also POSTs a coverage XML rendered from `coverage_template` (see `examples/s3_coverage_template.xml`).
- **Duplicate check**: when both `identity_check_seconds` and `file_pattern` are set, a new file is skipped if an existing granule has every other parsed filename field equal and a `start_time` within the tolerance.

## Conventions

- Import datetime as `import datetime as dt`.
- Tests use `unittest.mock` heavily and never contact a real GeoServer. They usually import the function under test inside the test body.
