# The constants and fixtures live in plugin_fixtures, a plain module, so the store CLI's tests
# (src/store_cli) load the same ones: they reach this folder through their pytest `pythonpath`.
pytest_plugins = ["plugin_fixtures"]
