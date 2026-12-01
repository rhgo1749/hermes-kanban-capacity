"""Repository-root pytest conftest.

The repository root *is* the plugin package (``plugin.yaml`` + ``__init__.py``
at root so ``hermes plugins install <owner>/<repo>`` is a single command).
pytest's default ``pytest_collect_directory`` turns any directory with an
``__init__.py`` into a ``Package`` and imports that ``__init__.py`` as a test
module during node setup — the plugin's relative imports are valid only
inside the plugin package, so the import explodes and every test errors.

The root directory node itself is created through the hook proxy of the
rootdir's *parent*, so a directory-scoped conftest hook cannot see it; the
override is registered as a global plugin in ``pytest_configure`` instead.
Keep the root a plain collection directory — tests load the plugin
explicitly (by path, exactly as the official Hermes loader imports it).
"""

from pathlib import Path

from pytest import Dir

ROOT = Path(__file__).resolve().parent


class _RootDirStaysPlain:
    """Collect the repository root as a plain Dir, never as a Package."""

    def pytest_collect_directory(self, path, parent):
        if Path(path).resolve() == ROOT:
            return Dir.from_parent(parent, path=Path(path))
        return None


def pytest_configure(config):
    config.pluginmanager.register(_RootDirStaysPlain(), "hc-rootdir-plain")


def pytest_unconfigure(config):
    plugin = config.pluginmanager.get_plugin("hc-rootdir-plain")
    if plugin is not None:
        config.pluginmanager.unregister(plugin)
