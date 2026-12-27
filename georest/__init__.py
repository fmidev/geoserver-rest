#!/usr/bin/env python
#
# Author(s):
#
#     Panu Lahtinen <panu.lahtinen@fmi.fi>

"""Interface to Geoserver REST API."""


import datetime as dt
import logging
import os

try:
    import requests
except ImportError:
    requests = None
import trollsift
from geoserver.catalog import Catalog, FailedRequestError
from geoserver.support import DimensionInfo, write_string

from georest import utils

# These layer attributes can be set
LAYER_ATTRIBUTES = ["title", "abstract", "keywords"]
LAYER_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%f%z"
S3_PROPERTY_URL = "{host}workspaces/{workspace}/coveragestores/{layer_name}/file.imagemosaic?configure=none"
S3_GRANULE_URL = "{host}workspaces/{workspace}/coveragestores/{layer_name}/remote.imagemosaic"
S3_COVERAGE_URL = "{host}workspaces/{workspace}/coveragestores/{layer_name}/coverages"
S3_LAYER_URL = "{host}workspaces/{workspace}/layers/{layer_name}"

# Mapping of WMS Attribution config keys to the keys used by geoserver-restconfig Layer objects
ATTRIBUTION_CATALOG_KEYS = {
    "title": "title",
    "href": "href",
    "logo_url": "url",
    "logo_type": "type",
    "logo_width": "width",
    "logo_height": "height",
}
# Mapping of WMS Attribution config keys to the keys used by the GeoServer REST API
ATTRIBUTION_REST_KEYS = {
    "title": "title",
    "href": "href",
    "logo_url": "logoURL",
    "logo_type": "logoType",
    "logo_width": "logoWidth",
    "logo_height": "logoHeight",
}

logger = logging.getLogger(__name__)


def connect_to_gs_catalog(config):
    """Connect to Geoserver."""
    cat = Catalog(config.get("host"),
                  config.get("user"),
                  config.get("passwd"))
    logger.debug("Connected to Geoserver at %s", config.get("host"))

    return cat


def create_workspace(workspace, cat):
    """Create workspace if not already available."""
    if cat.get_workspace(workspace) is None:
        cat.create_workspace(workspace, workspace)
        logger.info("Created workspace '%s'", workspace)


def create_layers(config, *, update_existing_layers=True):
    """Create configured layers, optionally skipping stores that already exist."""
    property_file = utils.create_property_files(config)
    try:
        cat = connect_to_gs_catalog(config)
        _create_layers(config, cat, property_file, update_existing_layers)
    finally:
        utils.delete_temp(property_file)


def _collect_layer_metadata(config, layer_config):
    """Collect metadata for adding it to a layer."""
    meta = config.get("common_items", dict()).copy()
    meta['host'] = config['host']
    meta.update(layer_config)
    if "title" not in meta and "title_pattern" in meta:
        meta["title"] = meta["title_pattern"]
    meta["layer_name"] = trollsift.compose(meta.get("name", meta.get("layer_pattern")), meta)
    meta["workspace"] = config["workspace"]
    return meta


def _create_layers(config, cat, property_file, update_existing_layers):
    """Create all configured layers."""
    workspace = config["workspace"]
    dimensions = config["dimensions"]

    # Make sure the workspace exists
    create_workspace(workspace, cat)

    layer_directories = utils.get_exposed_layer_directories(config)

    # Create all the configured layers and add time dimension
    for layer_config in config["layers"]:
        meta = _collect_layer_metadata(config, layer_config)
        layer_name = meta['layer_name']
        if layer_name is None:
            logger.error("No layer name defined!")
            logger.error("Config items: %s", str(meta))
            continue

        store_exists = cat.get_store(layer_name, workspace=workspace) is not None
        if store_exists and not update_existing_layers:
            logger.info("Skipping existing layer '%s' in workspace '%s'", layer_name, workspace)
            continue

        # Write WKT to .prj for all existing files before creating the
        #   layer.  This is optional, and can help with files without
        #   embedded projection metadata, or the embedded metadata is in a format
        #   Geoserver doesn't understand.
        utils.write_wkt_for_files(config, layer_directories[layer_name])

        if store_exists or _create_layer(cat, workspace, layer_name, property_file):
            if not add_layer_metadata(cat, workspace, layer_name, dimensions, meta, style=config.get("style")):
                continue
            # Delete the empty image from database (does not remove the file)
            for fname in config["properties"].get("files", []):
                delete_granule(cat, workspace, layer_name, fname)


def add_layer_metadata(cat, workspace, layer_name, dimensions, meta, style=None):
    """Add metadata for the given layer."""
    coverage = cat.get_resource(workspace=workspace, store=layer_name)
    if coverage is None:
        logger.error("Could not get coverage for workspace '%s' and store '%s'",
                     workspace, layer_name)
        return False
    for attribute in LAYER_ATTRIBUTES:
        if attribute in meta:
            attr = _get_and_clean_attribute(meta[attribute])
            if isinstance(attr, str):
                attr = trollsift.compose(attr, meta)
            setattr(coverage, attribute, attr)

    # Add dimensions
    for _, dim in dimensions.items():
        coverage = add_dimension(coverage, dim)

    coverage = _add_cache_age_max(coverage, meta.get("cache_age_max", None))
    coverage = _add_projection_policy(coverage, meta.get("projection_policy", None))

    # Save the added metadata
    cat.save(coverage)

    if not _update_layer(cat, workspace, layer_name, style, meta):
        return False
    logger.info(
        "Metadata written for layer '%s' on workspace '%s'", layer_name, workspace
    )
    return True


def _update_layer(cat, workspace, layer_name, style, meta):
    """Set the styles and attribution of the layer.

    Return False if the layer is needed but can't be found.
    """
    attribution = meta.get("attribution")
    if style is None and not attribution:
        return True
    layer = cat.get_layer(f"{workspace}:{layer_name}")
    if layer is None:
        logger.error("Could not get layer '%s:%s', style and attribution not set", workspace, layer_name)
        return False
    _set_styles(cat, layer, style)
    _add_attribution(layer, attribution, meta)
    cat.save(layer)
    return True


def _set_styles(cat, layer, style):
    """Set the default and additional styles for the layer."""
    if style is None:
        return
    layer._set_default_style(
        cat.get_style(style["default_style"]["name"], workspace=style["default_style"].get("workspace"))
    )

    if style.get("additional_styles"):
        gs_styles = []
        for style_ in style["additional_styles"]:
            gs_styles.append(cat.get_style(style_["name"], workspace=style_.get("workspace")))
        layer._set_alternate_styles(gs_styles)


def _merge_attribution(attribution, meta, existing, key_map):
    """Merge configured WMS Attribution items with the existing ones.

    *attribution* is the configured dictionary using the config keys (see *ATTRIBUTION_CATALOG_KEYS*),
    *existing* the current attribution using the target keys given by *key_map*. String values are
    composed with *meta* to fill in placeholders. The result uses the keys of *key_map*.
    """
    merged = {key: existing.get(key) for key in key_map.values()}
    for key, value in attribution.items():
        if key not in key_map:
            logger.warning("Unknown attribution item '%s' ignored", key)
            continue
        if value is not None:
            value = trollsift.compose(str(value), meta)
        merged[key_map[key]] = value

    return merged


def _get_layer_attribution(layer):
    """Get the current attribution of a Catalog layer as a dictionary of strings."""
    try:
        attribution = layer.attribution
    except AttributeError:
        # The layer has no attribution set
        return {}
    # geoserver-restconfig may return XML elements instead of their text content
    return {key: getattr(val, "text", val) for key, val in attribution.items()}


def _add_attribution(layer, attribution, meta):
    """Add WMS Attribution to a Catalog layer."""
    if not attribution:
        return
    existing = _get_layer_attribution(layer)
    layer.attribution = _merge_attribution(attribution, meta, existing, ATTRIBUTION_CATALOG_KEYS)


def _get_and_clean_attribute(attribute):
    """Get and clean attribute."""
    try:
        # The attribute can be in a text file
        with open(attribute, 'r') as fid:
            attribute = fid.read()
    except (FileNotFoundError, TypeError):
        pass
    try:
        # Or as a string
        attribute = attribute.strip()
    except AttributeError:
        pass

    return attribute


def _create_layer(cat, workspace, layer_name, property_file):
    """Create a layer."""
    try:
        create_layer(cat, workspace, layer_name, property_file)
    except FailedRequestError as err:
        logger.error("Failed to create layer '%s' to workspace '%s'",
                     layer_name, workspace)
        logger.error(err)
        return False
    return True


def create_layer(cat, workspace, layer, property_file):
    """Create an image mosaic to a workspace."""
    cat.create_imagemosaic(layer, property_file, workspace=workspace)
    logger.info("Layer '%s' created to workspace '%s'", layer, workspace)


def add_dimension(coverage, dim):
    """Add dimension for the layer."""
    metadata = coverage.metadata.copy()
    dim_info = DimensionInfo(
        dim["name"],
        dim["enabled"],
        dim["presentation"],
        resolution=dim.get("resolution"),
        units=dim.get("units"),
        unitSymbol=dim.get("unitSymbol"),
        strategy=dim.get("strategy"),
        nearestMatchEnabled=dim.get("nearestMatchEnabled"),
    )
    metadata[dim["name"]] = dim_info
    coverage.metadata = metadata

    return coverage


def _add_cache_age_max(coverage, cache_age_max):
    """Add maximum cache age parameter to HTTP responses."""
    if cache_age_max is None:
        return coverage
    metadata = coverage.metadata.copy()
    metadata["cacheAgeMax"] = str(cache_age_max)
    metadata["cachingEnabled"] = "true"
    coverage.metadata = metadata

    return coverage


def _add_projection_policy(coverage, projection_policy):
    if projection_policy is None:
        return coverage
    coverage.projection_policy = projection_policy
    # ugly hack to fix a (possible) bug in geoserver-restconfig
    # differences in names for projection_policy/ProjectionPolicy
    # make it so that the projection_policy is not written in the message
    coverage.dirty["projectionPolicy"] = projection_policy
    coverage.writers["projectionPolicy"] = write_string("projectionPolicy")

    return coverage


def create_s3_layers(config):
    """Create all configured layers for S3 based imagery."""
    for layer_config in config["layers"]:
        meta = _collect_layer_metadata(config, layer_config)
        property_file = utils.create_property_files(config, metadata=meta)
        try:
            _create_s3_layers(config, property_file, meta)
        finally:
            utils.delete_temp(property_file)


def _create_s3_layers(config, property_file, meta):
    if requests is None:
        raise ImportError("'requests' is needed for S3 layer creation.")
    _send_properties(config, property_file, meta)
    add_s3_granule(config, meta)
    _configure_coverage(config, meta)
    _configure_layer_attribution(config, meta)


def _send_properties(config, property_file, meta):
    url = trollsift.compose(S3_PROPERTY_URL, meta)
    headers = {'Content-type': 'application/zip'}
    auth = (config['user'], config['passwd'])
    with open(property_file, 'rb') as data:
        _ = requests.put(url, data=data, headers=headers, auth=auth)


def add_s3_granule(config, meta):
    """Add a file in S3 bucket to image mosaic."""
    url = trollsift.compose(S3_GRANULE_URL, meta)
    data = meta['image_url']
    headers = {'Content-type': 'text/plain'}
    auth = (config['user'], config['passwd'])
    req = requests.post(url, data=data, headers=headers, auth=auth)
    if req.status_code == requests.codes.accepted:
        logger.info(f"Granule '{data}' added to '{meta['workspace']}:{meta['layer_name']}'")
    else:
        logger.error(f"Adding granule '{data}' failed with status code {req.status_code}")


def _configure_coverage(config, meta):
    coverage_xml = _create_coverage_xml(config, meta)
    url = trollsift.compose(S3_COVERAGE_URL, meta)
    headers = {'Content-type': 'text/xml'}
    auth = (config['user'], config['passwd'])
    _ = requests.post(url, data=coverage_xml, headers=headers, auth=auth)


def _configure_layer_attribution(config, meta):
    """Set WMS Attribution for a layer using the REST API directly."""
    attribution = meta.get("attribution")
    if not attribution:
        return
    url = trollsift.compose(S3_LAYER_URL, meta)
    auth = (config['user'], config['passwd'])

    req = requests.get(url + ".json", auth=auth)
    if req.status_code != requests.codes.ok:
        # Without the current values the update would erase the items that are not configured
        logger.error(f"Could not read layer '{meta['workspace']}:{meta['layer_name']}', status code "
                     f"{req.status_code}. Attribution not set.")
        return
    existing = req.json().get("layer", {}).get("attribution", {})

    merged = _merge_attribution(attribution, meta, existing, ATTRIBUTION_REST_KEYS)
    merged = {key: val for key, val in merged.items() if val is not None}
    req = requests.put(url, json={"layer": {"attribution": merged}},
                       headers={'Content-type': 'application/json'}, auth=auth)
    if req.status_code == requests.codes.ok:
        logger.info(f"Attribution set for layer '{meta['workspace']}:{meta['layer_name']}'")
    else:
        logger.error(f"Setting attribution for '{meta['workspace']}:{meta['layer_name']}' "
                     f"failed with status code {req.status_code}")


def _create_coverage_xml(config, meta):
    template = config['coverage_template']
    try:
        with open(template, 'r') as fid:
            template = fid.read()
    except (FileNotFoundError, TypeError):
        pass
    meta['title'] = trollsift.compose(meta['title_pattern'], meta)
    meta['abstract'] = trollsift.compose(_get_and_clean_attribute(meta['abstract']), meta)

    return trollsift.compose(template, meta)


def get_layer_coverage(cat, store, store_obj):
    """Get correct layer coverage from a store."""
    coverages = cat.mosaic_coverages(store_obj)

    # Find the correct coverage
    coverage = None
    for cov in coverages["coverages"]["coverage"]:
        if store == cov['name']:
            coverage = cov
            break

    if coverage is None:
        logger.warning("Layer '%s' not found", store)

    return coverage


def get_layer_granules(cat, coverage, store_obj):
    """Get all granules in a layer."""
    granules = cat.list_granules(coverage['name'], store_obj)

    return granules


def add_file_to_mosaic(config, fname_in, filesystem='posix'):
    """Add a file to image mosaic.

    This function wraps some boilerplate around adding a granule to a layer.

    """
    fname = utils.convert_file_path(config, fname_in, keep_subpath=config.get("keep_subpath", False))
    identity_check_seconds = config.get("identity_check_seconds")

    store = _get_store_name_from_filename(config, fname)

    cat = connect_to_gs_catalog(config)
    workspace = config["workspace"]
    if utils.file_in_granules(cat, workspace, store, fname,
                              identity_check_seconds, config["file_pattern"]):
        return

    # Add the granule metadata to Geoserver
    if filesystem == 'posix':
        # Write WKT to file if configured
        utils.write_wkt(config, fname_in)
        add_granule(cat, workspace, store, fname)
    elif filesystem == 's3':
        meta = {
            'host': config['host'],
            'workspace': workspace,
            'layer_name': store,
            'image_url': fname,
        }
        add_s3_granule(config, meta)
    else:
        raise NotImplementedError("Can't add granules to filesystem '%s'" % filesystem)


def add_granule(cat, workspace, store, file_path):
    """Add a file to image mosaic.

    cat: Geoserver Catalog object
    workspace: name of the used workspace
    store: name of the store/layer where file is added
    file_path: full path where the new file is in the geoserver host machine

    """
    try:
        cat.add_granule(file_path, store, workspace)
        logger.info("Granule '%s' added to '%s:%s'",
                    os.path.basename(file_path), workspace, store)
    except (FailedRequestError, ConnectionRefusedError) as err:
        logger.error("Adding granule '%s' failed: %s", file_path, str(err))


def _get_store_name_from_filename(config, fname):
    """Parse store name from filename."""
    file_pattern = config["file_pattern"]
    file_parts = trollsift.parse(file_pattern, os.path.basename(fname))

    if "layer_id" in config:
        layer_id = file_parts[config["layer_id"]]
        return config["layers"][layer_id]
    if "layer_name_template" in config:
        layer_name = trollsift.compose(config["layer_name_template"], file_parts)
        return layer_name
    raise ValueError("Either 'layer_id' or 'layer_name_template' must be defined in config")


def delete_file_from_mosaic(config, fname):
    """Delete a file from image mosaic.

    This functions wraps some boilerplate around deleting a granule from a layer.

    """
    store = _get_store_name_from_filename(config, fname)

    cat = connect_to_gs_catalog(config)
    delete_granule(cat, config["workspace"], store, fname)


def delete_granule(cat, workspace, store, fname):
    """Delete a file from image mosaic."""
    fname = os.path.basename(fname)
    store_obj = cat.get_store(store, workspace)

    coverage = get_layer_coverage(cat, store, store_obj)
    granules = get_layer_granules(cat, coverage, store_obj)
    # Find the ID for the file to be removed
    id_ = None
    for granule in granules['features']:
        if fname in granule['properties']['location']:
            id_ = granule['id']
            break
    if id_ is not None:
        cat.delete_granule(coverage['name'], store_obj, id_,
                           workspace)
        logger.info("Granule '%s' removed", fname)


def delete_old_files_from_mosaics_and_fs(config):
    """Delete a file from image mosaic.

    This functions wraps some boilerplate around deleting a granule from a layer.

    """
    cat = connect_to_gs_catalog(config)
    workspace = config["workspace"]
    max_age = dt.datetime.utcnow() - dt.timedelta(minutes=config["max_age"])

    for store in utils.get_layers_for_delete_granules(config):
        store_obj = cat.get_store(store, workspace)
        logger.debug("Getting coverage for %s", store)
        coverage = get_layer_coverage(cat, store, store_obj)
        logger.debug("Getting granules for %s", store)
        granules = get_layer_granules(cat, coverage, store_obj)
        for granule in granules['features']:
            tim = dt.datetime.strptime(granule["properties"]["time"], LAYER_TIME_FORMAT)
            if tim.replace(tzinfo=None) < max_age:
                _delete_id_from_gs(cat, workspace, store, store_obj, granule)
                _delete_files_from_fs(config, granule["properties"]["location"])


def _delete_id_from_gs(cat, workspace, store, store_obj, granule):
    id_ = granule["id"]
    fname = os.path.basename(granule["properties"]["location"])
    logger.debug("Removing granule '%s' from %s:%s", fname, workspace, store)
    cat.delete_granule(store, store_obj, id_, workspace)
    logger.info("Granule '%s' removed from %s:%s", fname, workspace, store)


def _delete_files_from_fs(config, gs_location):
    delete_files = config.get("delete_files", False)
    if not delete_files:
        return
    fs_path = utils.convert_file_path(config, gs_location, inverse=True, keep_subpath=config.get("keep_subpath", False))
    _delete_file_from_fs(config, fs_path)
    _delete_file_from_fs(config, fs_path, replace_extension="prj")


def _delete_file_from_fs(config, fs_path, replace_extension=None):
    if replace_extension:
        fs_path = os.path.splitext(fs_path)[0] + "." + replace_extension
    try:
        # Run inside try-except block instead of checking if file exists
        # in case file is deleted between the check and the actual deletion
        os.remove(fs_path)
        logger.info("File %s deleted", fs_path)
    except FileNotFoundError:
        logger.warning("File %s not available on filesystem", fs_path)
