#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# Author(s):
#
#     Panu Lahtinen <panu.lahtinen@fmi.fi>

"""Unittests for Geoserver REST methods."""

from copy import deepcopy
from unittest import TestCase, mock


@mock.patch("georest.Catalog")
def test_connect_to_gs_catalog(Catalog):
    """Test connecting Geoserver catalog."""
    from georest import connect_to_gs_catalog

    config = {"host": "foo", "user": "user", "passwd": "passwd"}
    _ = connect_to_gs_catalog(config)

    Catalog.assert_called_with(config["host"], config["user"], config["passwd"])


def test_create_workspace():
    """Test creating a workspace."""
    from georest import create_workspace

    cat = mock.MagicMock()
    workspace = "workspace"

    create_workspace(workspace, cat)
    cat.get_workspace.assert_called_with(workspace)
    cat.create_workspace.assert_not_called()

    cat.get_workspace.return_value = None

    create_workspace(workspace, cat)
    cat.create_workspace.assert_called_with(workspace, workspace)


def test_collect_layer_metadata_no_common_items():
    """Test collecting metadata."""
    from georest import _collect_layer_metadata

    config = {"host": "hostname", "workspace": "workspace"}
    layer_config = {"bar": "bar2", "baz": "baz", "title_pattern": "title_pattern", "cache_age_max": 86400,
                    "layer_pattern": "layer_pattern"}

    meta = _collect_layer_metadata(config, layer_config)
    assert meta["bar"] == layer_config["bar"]
    assert meta["baz"] == layer_config["baz"]
    assert meta["title"] == layer_config["title_pattern"]
    assert meta["cache_age_max"] == 86400


def test_collect_layer_metadata_with_common_items():
    """Test collecting metadata."""
    from georest import _collect_layer_metadata

    config = {"host": "hostname", "workspace": "workspace",
              "common_items": {"foo": "foo", "bar": "bar1", "baz": "baz", "title": "title",
                               "cache_age_max": 86400, "layer_pattern": "layer_pattern"}}
    layer_config = {"bar": "bar2", "title_pattern": "title_pattern"}
    meta = _collect_layer_metadata(config, layer_config)
    assert meta["foo"] == config["common_items"]["foo"]
    assert meta["baz"] == config["common_items"]["baz"]
    assert meta["title"] == config["common_items"]["title"]
    assert meta["cache_age_max"] == config["common_items"]["cache_age_max"]


def _create_extra_files(tempdir, files):
    """Create some empty files."""
    import os

    out_files = []
    for fname in files:
        fname = os.path.join(tempdir, fname)
        with open(fname, "w") as fid:
            fid.write("")
        out_files.append(fname)

    return out_files


CREATE_LAYERS_CONFIG = {
    "host": "host",
    "workspace": "workspace",
    "common_items": {"cache_age_max": 86400, "projection_policy": "FORCE_DECLARED"},
    "properties": {"foo": {"bar": "baz"}},
    "dimensions": {
        "time_dimension": {
            "name": "name",
            "enabled": "enabled",
            "presentation": "presentation",
            "resolution": "resolution",
            "units": "units",
            "nearestMatchEnabled": "nearestMatchEnabled",
        },
    },
    "layers": [
        {"name": "colorized_ir_clouds", "title": "Title text", "abstract": "Abstract", "keywords": ["kw1", "kw2"]},
    ],
}

CREATE_LAYERS_WITH_STYLE_CONFIG = deepcopy(CREATE_LAYERS_CONFIG)
CREATE_LAYERS_WITH_STYLE_CONFIG["style"] = {
    "default_style": {"name": "style", "workspace": "workspace"},
    "additional_styles": [
        {"name": "additional_style1", "workspace": "workspace"},
        {"name": "additional_style2", "workspace": "workspace"},
    ],
}


def _run_create_layers_cli(config, tmp_path, *options):
    import yaml

    from georest.layers_create import run

    config["exposed_base_dir"] = str(tmp_path)
    config_file = tmp_path / "layers.yaml"
    config_file.write_text(yaml.safe_dump(config))
    with mock.patch("sys.argv", ["create_layers.py", *options, str(config_file)]):
        run()


@mock.patch("georest.utils.write_wkt_for_files")
@mock.patch("georest.delete_granule")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_cli_skips_existing_layers(connect_to_gs_catalog, delete_granule, write_wkt, tmp_path):
    """Only create, configure and clean up the new layer in a mixed batch."""
    config = deepcopy(CREATE_LAYERS_CONFIG)
    config["layers"].append({"name": "new"})
    prototype = tmp_path / "prototype.tif"
    prototype.touch()
    config["properties"]["files"] = [str(prototype)]
    cat = connect_to_gs_catalog.return_value
    cat.get_store.side_effect = [mock.sentinel.existing, None]

    _run_create_layers_cli(config, tmp_path)

    write_wkt.assert_called_once_with(mock.ANY, str(tmp_path / "new"))
    cat.create_imagemosaic.assert_called_once_with("new", mock.ANY, workspace="workspace")
    cat.get_resource.assert_called_once_with(workspace="workspace", store="new")
    cat.save.assert_called_once_with(cat.get_resource.return_value)
    delete_granule.assert_called_once_with(cat, "workspace", "new", str(prototype))


@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_cli_updates_existing_layers_on_request(connect_to_gs_catalog, tmp_path):
    """Allow an explicit metadata update without recreating the store."""
    config = deepcopy(CREATE_LAYERS_CONFIG)
    config["layers"][0]["attribution"] = {"title": "Updated title"}
    cat = connect_to_gs_catalog.return_value
    layer = cat.get_layer.return_value
    layer.attribution = {"href": "https://example.com/"}

    _run_create_layers_cli(config, tmp_path, "--update-existing-layers")

    cat.create_imagemosaic.assert_not_called()
    assert layer.attribution["title"] == "Updated title"
    assert layer.attribution["href"] == "https://example.com/"
    cat.save.assert_any_call(layer)


@mock.patch("georest.DimensionInfo")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers(connect_to_gs_catalog, DimensionInfo):
    """Test creating layers when they already exist."""
    import tempfile

    from georest import create_layers

    config = deepcopy(CREATE_LAYERS_CONFIG)
    cat = mock.MagicMock()
    coverage = mock.MagicMock()
    cat.get_resource.return_value = coverage

    connect_to_gs_catalog.return_value = cat

    with tempfile.TemporaryDirectory() as tempdir:
        config["exposed_base_dir"] = tempdir
        create_layers(config.copy())

    cat.get_workspace.assert_called_with(config["workspace"])
    cat.get_store.assert_called_with(config["layers"][0]["name"],
                                     workspace=config["workspace"])
    cat.get_resource.assert_called_with(store=config["layers"][0]["name"],
                                        workspace=config["workspace"])
    cat.save.assert_called_once()
    assert "'cacheAgeMax', '86400'" in str(coverage.mock_calls)
    assert "'cachingEnabled', 'true'" in str(coverage.mock_calls)
    assert "'projectionPolicy', 'FORCE_DECLARED'" in str(coverage.mock_calls)


@mock.patch("georest.DimensionInfo")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_already_exist(connect_to_gs_catalog, DimensionInfo):
    """Test creating layers when they already exist."""
    import tempfile

    from georest import create_layers

    config = deepcopy(CREATE_LAYERS_CONFIG)
    cat = mock.MagicMock()
    coverage = mock.MagicMock()
    cat.get_resource.return_value = coverage

    connect_to_gs_catalog.return_value = cat

    config["common_items"] = {"area_name": "europe",
                              "layer_pattern": "{area_name}_{product_name}"}
    config["layers"].append({"product_name": "layer2_name",
                             "title": "Title for layer2"})

    with tempfile.TemporaryDirectory() as tempdir:
        config["exposed_base_dir"] = tempdir
        create_layers(config.copy())

    cat.get_store.assert_called_with("europe_layer2_name",
                                     workspace=config["workspace"])
    cat.get_resource.assert_called_with(store="europe_layer2_name",
                                        workspace=config["workspace"])
    assert cat.save.call_count == 2


@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_with_style(connect_to_gs_catalog):
    """Test creating layers when they already exist."""
    import tempfile

    from georest import create_layers

    config = deepcopy(CREATE_LAYERS_WITH_STYLE_CONFIG)
    cat = mock.MagicMock()
    coverage = mock.MagicMock()
    cat.get_resource.return_value = coverage

    connect_to_gs_catalog.return_value = cat

    with tempfile.TemporaryDirectory() as tempdir:
        config["exposed_base_dir"] = tempdir
        create_layers(config.copy())

    assert "call.get_style('style', workspace='workspace')" in str(cat.mock_calls)
    assert "call.get_style('additional_style1', workspace='workspace')" in str(cat.mock_calls)
    assert "call.get_style('additional_style2', workspace='workspace')" in str(cat.mock_calls)
    assert "_set_default_style" in str(cat.mock_calls)
    assert "_set_alternate_styles" in str(cat.mock_calls)


@mock.patch("georest.delete_granule")
@mock.patch("georest.DimensionInfo")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_layer_with_extra_files(connect_to_gs_catalog, DimensionInfo, delete_granule):
    """Test creating layers when they already exist."""
    import tempfile

    from georest import create_layers

    config = deepcopy(CREATE_LAYERS_CONFIG)
    cat = mock.MagicMock()
    coverage = mock.MagicMock()
    cat.get_resource.return_value = coverage

    connect_to_gs_catalog.return_value = cat

    cat.get_store.return_value = None

    with tempfile.TemporaryDirectory() as tempdir:
        # Write extra file(s)
        files = ["file1.tif", "file2.tif"]
        files = _create_extra_files(tempdir, files)
        config["properties"]["files"] = files
        config["exposed_base_dir"] = tempdir
        create_layers(config.copy())

    cat.create_imagemosaic.assert_called()
    # delete_granule() will be called once per file for each layer
    assert delete_granule.call_count == 2


@mock.patch("georest.DimensionInfo")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_creation_fails(connect_to_gs_catalog, DimensionInfo):
    """Test creating layers when they already exist."""
    import tempfile

    from geoserver.catalog import FailedRequestError

    from georest import create_layers

    config = deepcopy(CREATE_LAYERS_CONFIG)
    cat = mock.MagicMock()
    coverage = mock.MagicMock()
    cat.get_resource.return_value = coverage
    cat.get_store.return_value = None

    connect_to_gs_catalog.return_value = cat
    cat.create_imagemosaic.side_effect = FailedRequestError

    with tempfile.TemporaryDirectory() as tempdir:
        config["exposed_base_dir"] = tempdir
        create_layers(config.copy())

    cat.create_imagemosaic.assert_called()


def test_get_layer_coverage():
    """Test retrieving layer coverage."""
    from georest import get_layer_coverage

    # This is the structure returned by cat.mosaic_coverages()
    coverages = {"coverages":
                 {"coverage": [{"name": "name1"},
                               {"name": "name2"}]
                  }
                 }
    cat = mock.MagicMock()
    cat.mosaic_coverages.return_value = coverages
    store_obj = mock.MagicMock()

    # Store does not exist
    res = get_layer_coverage(cat, "foo", store_obj)
    assert res is None

    res = get_layer_coverage(cat, "name2", store_obj)
    assert res == coverages["coverages"]["coverage"][1]


ADD_FILE_TO_MOSAIC_CONFIG = {
    "host": "http://host/",
    "user": "user",
    "passwd": "passwd",
    "workspace": "satellite",
    "geoserver_target_dir": "/mnt/data",
    "keep_subpath": False,
    "file_pattern": "{area}_{productname}.tif",
    "layer_id": "productname",
    "layers": {"airmass": "airmass_store"},
}

ADD_FILE_TO_MOSAIC_LAYERTEMPLATE_CONFIG = {
    "host": "http://host/",
    "user": "user",
    "passwd": "passwd",
    "workspace": "satellite",
    "geoserver_target_dir": "/mnt/data",
    "keep_subpath": False,
    "file_pattern": "{area}_{productname}.tif",
    "layer_name_template": "{productname}_{area}",
}

ADD_FILE_TO_MOSAIC_FAIL_CONFIG = {
    "host": "http://host/",
    "user": "user",
    "passwd": "passwd",
    "workspace": "satellite",
    "geoserver_target_dir": "/mnt/data",
    "keep_subpath": False,
    "file_pattern": "{area}_{productname}.tif",
}


@mock.patch("georest.utils.file_in_granules")
@mock.patch("georest.connect_to_gs_catalog")
def test_add_file_to_mosaic(connect_to_gs_catalog, file_in_granules):
    """Test adding files to image mosaic."""
    from georest import add_file_to_mosaic

    config = deepcopy(ADD_FILE_TO_MOSAIC_CONFIG)

    # Returns False if the file isn't in database
    file_in_granules.return_value = False
    add_granule = mock.MagicMock()
    cat = mock.MagicMock(add_granule=add_granule)
    connect_to_gs_catalog.return_value = cat

    fname_in = "/path/to/europe_airmass.tif"

    add_file_to_mosaic(config, fname_in)

    connect_to_gs_catalog.assert_called_with(config)
    add_granule.assert_called_with("/mnt/data/europe_airmass.tif", "airmass_store", "satellite")
    add_file_to_mosaic(config, fname_in)


@mock.patch("georest.utils.file_in_granules")
@mock.patch("georest.connect_to_gs_catalog")
def test_add_file_to_mosaic_layertemplate(connect_to_gs_catalog, file_in_granules):
    """Test adding files to image mosaic."""
    from georest import add_file_to_mosaic

    config = deepcopy(ADD_FILE_TO_MOSAIC_LAYERTEMPLATE_CONFIG)

    # Returns False if the file isn't in database
    file_in_granules.return_value = False
    add_granule = mock.MagicMock()
    cat = mock.MagicMock(add_granule=add_granule)
    connect_to_gs_catalog.return_value = cat

    fname_in = "/path/to/europe_airmass.tif"

    add_file_to_mosaic(config, fname_in)

    connect_to_gs_catalog.assert_called_with(config)
    add_granule.assert_called_with("/mnt/data/europe_airmass.tif", "airmass_europe", "satellite")
    add_file_to_mosaic(config, fname_in)


@mock.patch("georest.utils.file_in_granules")
@mock.patch("georest.connect_to_gs_catalog")
def test_add_file_to_mosaic_existing_file(connect_to_gs_catalog, file_in_granules):
    """Test adding an exisgint file to image mosaic."""
    from georest import add_file_to_mosaic

    config = deepcopy(ADD_FILE_TO_MOSAIC_CONFIG)

    add_granule = mock.MagicMock()
    cat = mock.MagicMock(add_granule=add_granule)
    connect_to_gs_catalog.return_value = cat

    fname_in = "/path/to/europe_airmass.tif"

    # The file is already added, should not re-add it
    file_in_granules.return_value = True
    add_file_to_mosaic(config, fname_in)
    add_granule.assert_not_called()


@mock.patch("georest.connect_to_gs_catalog")
def test_add_file_to_mosaic_failed_request(connect_to_gs_catalog):
    """Test that a failed file addition is handled."""
    from geoserver.catalog import FailedRequestError

    from georest import add_file_to_mosaic

    config = deepcopy(ADD_FILE_TO_MOSAIC_CONFIG)

    add_granule = mock.MagicMock()
    cat = mock.MagicMock(add_granule=add_granule)
    connect_to_gs_catalog.return_value = cat

    fname_in = "/path/to/europe_airmass.tif"

    # Check that failed request is handled
    add_granule.side_effect = FailedRequestError
    add_file_to_mosaic(config, fname_in)


@mock.patch("georest.connect_to_gs_catalog")
def test_add_file_to_mosaic_missing_config(connect_to_gs_catalog):
    """Test that a failed file addition is handled."""
    from georest import add_file_to_mosaic

    config = deepcopy(ADD_FILE_TO_MOSAIC_FAIL_CONFIG)

    add_granule = mock.MagicMock()
    cat = mock.MagicMock(add_granule=add_granule)
    connect_to_gs_catalog.return_value = cat

    fname_in = "/path/to/europe_airmass.tif"

    # Check that failed request is handled
    with TestCase().assertRaises(ValueError):
        add_file_to_mosaic(config, fname_in)


@mock.patch("georest.requests")
@mock.patch("georest.utils.file_in_granules")
@mock.patch("georest.connect_to_gs_catalog")
def test_add_file_to_mosaic_s3(connect_to_gs_catalog, file_in_granules, requests):
    """Test adding a file to image mosaic when data are in S3 object storage."""
    from georest import add_file_to_mosaic

    config = deepcopy(ADD_FILE_TO_MOSAIC_CONFIG)

    # Returns False if the file isn't in database
    file_in_granules.return_value = False
    add_granule = mock.MagicMock()
    cat = mock.MagicMock(add_granule=add_granule)
    connect_to_gs_catalog.return_value = cat

    fname_in = "https://bucket.host/europe_airmass.tif"

    add_file_to_mosaic(config, fname_in, filesystem='s3')

    call = requests.mock_calls[0]
    assert call.args[0] == "http://host/workspaces/satellite/coveragestores/airmass_store/remote.imagemosaic"
    expected = {'data': '/mnt/data/europe_airmass.tif',
                'headers': {'Content-type': 'text/plain'},
                'auth': ('user', 'passwd')}
    assert call.kwargs == expected


@mock.patch("georest.connect_to_gs_catalog")
def test_delete_file_from_mosaic(connect_to_gs_catalog):
    """Test deleting files from image mosaic."""
    from georest import delete_file_from_mosaic

    # This is the structure returned by cat.mosaic_coverages()
    coverages = {"coverages":
                 {"coverage": [{"name": "airmass_store"},
                               ]
                  }
                 }
    cat = mock.MagicMock()
    cat.mosaic_coverages.return_value = coverages
    connect_to_gs_catalog.return_value = cat

    config = {"workspace": "satellite",
              "geoserver_target_dir": "/mnt/data",
              "file_pattern": "{area}_{productname}.tif",
              "layer_id": "productname",
              "layers": {"airmass": "airmass_store"}}
    fname = "europe_airmass.tif"

    delete_file_from_mosaic(config, fname)

    connect_to_gs_catalog.assert_called_with(config)
    cat.get_store.assert_called_with("airmass_store", "satellite")
    cat.list_granules.assert_called()
    cat.delete_granule.assert_not_called()

    # This is the structure returned by cat.list_granules()
    granules = {"features": [{"properties": {"location": "/mnt/data/europe_airmass.tif"}, "id": "file-id"}]}
    cat.list_granules.return_value = granules

    delete_file_from_mosaic(config, fname)
    cat.delete_granule.assert_called()


@mock.patch("georest.connect_to_gs_catalog")
def test_delete_file_from_mosaic_layertemplate(connect_to_gs_catalog):
    """Test deleting files from image mosaic."""
    from georest import delete_file_from_mosaic

    # This is the structure returned by cat.mosaic_coverages()
    coverages = {
        "coverages": {
            "coverage": [
                {"name": "airmass1_europe"},
                {"name": "airmass2_europe"},
                {"name": "airmass1_global"},
                {"name": "airmass2_global"},
            ],
        }
    }
    cat = mock.MagicMock()
    cat.mosaic_coverages.return_value = coverages
    connect_to_gs_catalog.return_value = cat

    config = {
        "workspace": "satellite",
        "geoserver_target_dir": "/mnt/data",
        "file_pattern": "{area}_{productname}.tif",
        "layer_name_template": "{productname}_{area}",
        "delete_granule_layer_options": {"area": ["europe", "global"], "productname": ["airmass1", "airmass2"]},
    }
    fnames = ["europe_airmass1.tif", "global_airmass1.tif", "europe_airmass2.tif", "global_airmass2.tif"]

    for fname in fnames:
        delete_file_from_mosaic(config, fname)

    connect_to_gs_catalog.assert_called_with(config)
    assert cat.get_store.call_count == len(fnames)
    assert "call('airmass1_europe', 'satellite')" in str(cat.get_store.call_args_list)
    assert "call('airmass2_europe', 'satellite')" in str(cat.get_store.call_args_list)
    assert "call('airmass1_global', 'satellite')" in str(cat.get_store.call_args_list)
    assert "call('airmass2_global', 'satellite')" in str(cat.get_store.call_args_list)
    cat.list_granules.assert_called()
    cat.delete_granule.assert_not_called()

    # This is the structure returned by cat.list_granules()
    granules = {"features": [{"properties": {"location": "/mnt/data/europe_airmass1.tif"}, "id": "file-id"}]}
    cat.list_granules.return_value = granules

    delete_file_from_mosaic(config, fnames[0])
    cat.delete_granule.assert_called()


@mock.patch("georest.requests")
def test_create_s3_layers(requests):
    """Test creating layers from S3 data."""
    from georest import create_s3_layers

    config = {
        "host": "http://host/",
        "user": "user",
        "passwd": "passwd",
        "workspace": "workspace",
        "common_items": {
            "layer_pattern": "layer_pattern",
            "title_pattern": "title_pattern",
        },
        "coverage_template": "coverage_template",
        "properties": {
            "property1": {"prop1": "prop1"},
            "property2": {"prop2": "prop2"},

        },
        "layers": [
            {
                "product_name": "product_name",
                "product_title": "product_title",
                "image_url": "https://bucket.host/image.tif",
                "abstract": "abstract",
            }
        ]
        }

    create_s3_layers(config)

    first_call = requests.mock_calls[0]
    url = 'http://host/workspaces/workspace/coveragestores/layer_pattern/file.imagemosaic?configure=none'
    assert first_call.args[0] == url
    assert 'data' in first_call.kwargs
    assert first_call.kwargs["headers"] == {'Content-type': 'application/zip'}
    assert first_call.kwargs["auth"] == ('user', 'passwd')
    second_call = requests.mock_calls[1]
    url = 'http://host/workspaces/workspace/coveragestores/layer_pattern/remote.imagemosaic'
    assert second_call.args[0] == url
    expected = {'data': 'https://bucket.host/image.tif',
                'headers': {'Content-type': 'text/plain'},
                'auth': ('user', 'passwd')}
    assert second_call.kwargs == expected
    # The next two calls are checking the request status, skip those
    last_call = requests.mock_calls[-1]
    url = 'http://host/workspaces/workspace/coveragestores/layer_pattern/coverages'
    assert last_call.args[0] == url
    expected = {'data': 'coverage_template',
                'headers': {'Content-type': 'text/xml'},
                'auth': ('user', 'passwd')}
    assert last_call.kwargs == expected


ATTRIBUTION = {
    "title": "Data by {sensor_title}",
    "href": "https://example.com/",
    "logo_url": "https://example.com/logo.png",
    "logo_type": "image/png",
    "logo_width": 100,
    "logo_height": 50,
}
EMPTY_CATALOG_ATTRIBUTION = {"title": None, "href": None, "url": None, "type": None, "width": None, "height": None}


def _create_layers_with_mock_catalog(connect_to_gs_catalog, config, existing_attribution=None):
    """Run create_layers() with mocked Geoserver catalog and return the mocked layer."""
    import tempfile

    from georest import create_layers

    cat = mock.MagicMock()
    cat.get_resource.return_value = mock.MagicMock()
    layer = cat.get_layer.return_value
    layer.attribution = existing_attribution or EMPTY_CATALOG_ATTRIBUTION.copy()
    connect_to_gs_catalog.return_value = cat

    with tempfile.TemporaryDirectory() as tempdir:
        config["exposed_base_dir"] = tempdir
        create_layers(config)

    return cat, layer


@mock.patch("georest.DimensionInfo")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_with_attribution(connect_to_gs_catalog, DimensionInfo):
    """Test creating layers with WMS Attribution."""
    config = deepcopy(CREATE_LAYERS_CONFIG)
    config["layers"][0]["attribution"] = ATTRIBUTION.copy()
    config["layers"][0]["sensor_title"] = "SEVIRI"

    cat, layer = _create_layers_with_mock_catalog(connect_to_gs_catalog, config)

    cat.get_layer.assert_called_once_with("workspace:colorized_ir_clouds")
    assert layer.attribution == {
        "title": "Data by SEVIRI",
        "href": "https://example.com/",
        "url": "https://example.com/logo.png",
        "type": "image/png",
        "width": "100",
        "height": "50",
    }
    cat.save.assert_any_call(layer)


@mock.patch("georest.DimensionInfo")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_attribution_partial_update(connect_to_gs_catalog, DimensionInfo):
    """Test that only the configured attribution items are updated."""
    config = deepcopy(CREATE_LAYERS_CONFIG)
    config["layers"][0]["attribution"] = {"href": "https://new.example.com/"}
    existing = {"title": "Old title", "href": "https://old.example.com/", "url": None, "type": None,
                "width": "10", "height": "20"}

    _, layer = _create_layers_with_mock_catalog(connect_to_gs_catalog, config, existing_attribution=existing)

    expected = existing.copy()
    expected["href"] = "https://new.example.com/"
    assert layer.attribution == expected


@mock.patch("georest.DimensionInfo")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_attribution_from_common_items(connect_to_gs_catalog, DimensionInfo):
    """Test that the attribution can be given in common items and overridden per layer."""
    config = deepcopy(CREATE_LAYERS_CONFIG)
    config["common_items"] = {"attribution": {"title": "Common title", "href": "https://example.com/"}}
    config["layers"][0]["attribution"] = {"title": "Layer title"}

    _, layer = _create_layers_with_mock_catalog(connect_to_gs_catalog, config)

    assert layer.attribution["title"] == "Layer title"
    assert layer.attribution["href"] is None


@mock.patch("georest.DimensionInfo")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_without_style_or_attribution(connect_to_gs_catalog, DimensionInfo):
    """Test that the layer is not touched when there is no style or attribution."""
    config = deepcopy(CREATE_LAYERS_CONFIG)

    cat, _ = _create_layers_with_mock_catalog(connect_to_gs_catalog, config)

    cat.get_layer.assert_not_called()


def test_get_layer_attribution():
    """Test getting the existing attribution from a Catalog layer."""
    import xml.etree.ElementTree as ET

    from georest import _get_layer_attribution

    layer = mock.MagicMock()
    type(layer).attribution = mock.PropertyMock(side_effect=AttributeError("no attribution"))
    assert _get_layer_attribution(layer) == {}

    layer = mock.MagicMock()
    elem = ET.Element("title")
    elem.text = "Title"
    layer.attribution = {"title": elem, "href": None}
    assert _get_layer_attribution(layer) == {"title": "Title", "href": None}


def test_merge_attribution(caplog):
    """Test merging configured attribution with existing values."""
    import logging

    from georest import ATTRIBUTION_REST_KEYS, _merge_attribution

    attribution = {"title": "{sensor_title} data", "logo_width": 100, "foo": "bar"}
    existing = {"href": "https://example.com/", "logoWidth": 10}
    with caplog.at_level(logging.WARNING):
        res = _merge_attribution(attribution, {"sensor_title": "SEVIRI"}, existing, ATTRIBUTION_REST_KEYS)

    assert res == {"title": "SEVIRI data", "href": "https://example.com/", "logoURL": None, "logoType": None,
                   "logoWidth": "100", "logoHeight": None}
    assert "Unknown attribution item 'foo' ignored" in caplog.text


@mock.patch("georest.requests")
def test_create_s3_layers_with_attribution(requests, caplog):
    """Test creating layers from S3 data with WMS Attribution."""
    import logging

    from georest import create_s3_layers

    config = {
        "host": "http://host/",
        "user": "user",
        "passwd": "passwd",
        "workspace": "workspace",
        "common_items": {
            "layer_pattern": "layer_pattern",
            "title_pattern": "title_pattern",
            "attribution": {"title": "{product_title} by FMI", "logo_width": 100},
        },
        "coverage_template": "coverage_template",
        "properties": {"property1": {"prop1": "prop1"}},
        "layers": [
            {
                "product_name": "product_name",
                "product_title": "Product",
                "image_url": "https://bucket.host/image.tif",
                "abstract": "abstract",
            }
        ]
    }
    requests.get.return_value.status_code = requests.codes.ok
    requests.get.return_value.json.return_value = {
        "layer": {"attribution": {"href": "https://example.com/", "logoWidth": 10}}}
    requests.put.return_value.status_code = requests.codes.ok

    with caplog.at_level(logging.INFO):
        create_s3_layers(config)

    url = 'http://host/workspaces/workspace/layers/layer_pattern'
    requests.get.assert_called_once_with(url + ".json", auth=('user', 'passwd'))
    requests.put.assert_called_with(
        url,
        json={"layer": {"attribution": {"title": "Product by FMI", "href": "https://example.com/",
                                        "logoWidth": "100"}}},
        headers={'Content-type': 'application/json'},
        auth=('user', 'passwd'))
    assert "Attribution set for layer 'workspace:layer_pattern'" in caplog.text


@mock.patch("georest.requests")
def test_create_s3_layers_attribution_layer_not_found(requests, caplog):
    """Test that the S3 attribution is not set when the existing layer info can't be read."""
    import logging

    from georest import _configure_layer_attribution

    config = {"user": "user", "passwd": "passwd"}
    meta = {"host": "http://host/", "workspace": "workspace", "layer_name": "layer",
            "attribution": {"title": "Title"}}
    requests.get.return_value.status_code = 503

    with caplog.at_level(logging.ERROR):
        _configure_layer_attribution(config, meta)

    requests.put.assert_not_called()
    assert "Could not read layer 'workspace:layer', status code 503" in caplog.text


@mock.patch("georest.requests")
def test_create_s3_layers_attribution_put_fails(requests, caplog):
    """Test that a failed S3 attribution update is logged."""
    import logging

    from georest import _configure_layer_attribution

    config = {"user": "user", "passwd": "passwd"}
    meta = {"host": "http://host/", "workspace": "workspace", "layer_name": "layer",
            "attribution": {"title": "Title"}}
    requests.get.return_value.status_code = requests.codes.ok
    requests.get.return_value.json.return_value = {"layer": {}}
    requests.put.return_value.status_code = 500

    with caplog.at_level(logging.ERROR):
        _configure_layer_attribution(config, meta)

    assert requests.put.call_args.kwargs["json"] == {"layer": {"attribution": {"title": "Title"}}}
    assert "Setting attribution for 'workspace:layer' failed with status code 500" in caplog.text


@mock.patch("georest.delete_granule")
@mock.patch("georest.DimensionInfo")
@mock.patch("georest.connect_to_gs_catalog")
def test_create_layers_attribution_layer_not_found(connect_to_gs_catalog, DimensionInfo, delete_granule, caplog):
    """Test that a missing layer is logged, nothing is saved for it and the prototype granules are kept."""
    import logging
    import os
    import tempfile

    from georest import create_layers

    config = deepcopy(CREATE_LAYERS_CONFIG)
    config["layers"][0]["attribution"] = {"title": "Title"}
    cat = mock.MagicMock()
    cat.get_layer.return_value = None
    connect_to_gs_catalog.return_value = cat

    with tempfile.TemporaryDirectory() as tempdir, caplog.at_level(logging.ERROR):
        prototype = os.path.join(tempdir, "prototype.tif")
        open(prototype, "w").close()
        config["properties"]["files"] = [prototype]
        config["exposed_base_dir"] = tempdir
        create_layers(config)

    cat.save.assert_called_once_with(cat.get_resource.return_value)
    delete_granule.assert_not_called()
    assert "Could not get layer 'workspace:colorized_ir_clouds'" in caplog.text
