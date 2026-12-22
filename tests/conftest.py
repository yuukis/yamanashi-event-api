"""Runs the tests with tests/config.yaml instead of app/config.yaml."""
import os
import yaml
from app import service  # also checks that app/config.yaml itself is valid

# pytest loads this file before the test modules, so app.main has not read
# the metadata yet. The dict is changed in place because other modules hold
# a reference to it.
with open(os.path.join(os.path.dirname(__file__), "config.yaml"),
          encoding="utf-8") as yml:
    _test_config = yaml.safe_load(yml)
service.config.clear()
service.config.update(_test_config)
