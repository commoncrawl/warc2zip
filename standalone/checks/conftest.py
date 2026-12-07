"""Reuse the converter's fixtures and WACZ helper for standalone checks."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


def load_test_module(name):
    # Use distinct module names because pytest also loads this file as conftest.
    path = Path(__file__).resolve().parents[2] / "tests" / f"{name}.py"
    spec = spec_from_file_location(f"warc2zip_shared_{name}", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixtures = load_test_module("conftest")
warc_path = fixtures.warc_path
ia_server = fixtures.ia_server
make_wacz = load_test_module("test_wacz").make_wacz
