#!/usr/bin/env python
#
# Author(s):
#
#     Panu Lahtinen <panu.lahtinen@fmi.fi>

"""Create Geoserver ImageMosaic layers via REST API."""

import argparse
import logging

from georest import create_layers
from georest.utils import read_config


def run():
    """Create layers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", help="Path to the layer configuration file")
    parser.add_argument("--update-existing-layers", action="store_true",
                        help="Also update the metadata of existing layers")
    args = parser.parse_args()
    config = read_config(args.config)

    if "log_config" in config:
        logging.config.dictConfig(config["log_config"])
    logger = logging.getLogger("create_layers")
    create_layers(config, update_existing_layers=args.update_existing_layers)
    logger.info("Layer creation finished")
