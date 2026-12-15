# The plugin fixtures (sample manifests, a plugin source, a context signer, the signed minisign
# fixtures) are the runtime library's: src/plugin_sdk/tests is on this project's pytest
# `pythonpath`, as are its package_helpers. Only what tests the CLI alone lives here. Never name
# a module here after one in src/plugin_sdk/tests: it would silently shadow the library's.
pytest_plugins = ["plugin_fixtures"]
