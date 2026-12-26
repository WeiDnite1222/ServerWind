import logging
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from packaging.specifiers import SpecifierSet

from helpers.plugins import Plugin, PluginManager
from main import DEFAULT_CONFIG
from modules.shared import SimpleSettings


class PluginConfigTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.config = SimpleSettings(root / "root.yaml", DEFAULT_CONFIG)
        self.config["other"] = {"keep": True}
        self.config.save()
        app = SimpleNamespace(logger=logging.getLogger("test"), data_dir=root)
        self.manager = PluginManager(app, self.config)
        self.plugin = Plugin("demo", "Demo", "core", "1", SpecifierSet(),
                             "demo:main", root, tags={"internal": True})
        self.manager.plugins.append(self.plugin)
        self.plugin.entry = lambda context: None
        self.manager._init_plugin_entry = lambda plugin: True

    def test_disabled_internal_plugin_stays_disabled_after_reload(self):
        self.manager.enable_internal_plugins()
        self.config.load()
        self.assertEqual(self.config["plugin"], {"enabled": ["core:demo"], "initiated": True})
        self.assertTrue(self.manager.set_plugin_enabled(self.plugin, False))
        self.config.load()
        self.manager.enable_internal_plugins()
        self.assertFalse(self.plugin.enabled)
        self.assertEqual(self.config["plugin"]["enabled"], [])
        self.assertEqual(self.config["other"], {"keep": True})

    def test_failed_save_restores_config_and_runtime(self):
        previous = self.config.copy()
        with patch.object(self.config, "save", side_effect=OSError) as save, patch.object(self.manager, "_show_error"):
            self.assertFalse(self.manager.set_plugin_enabled(self.plugin, True))
            save.assert_called_once()
        self.assertFalse(self.plugin.enabled)
        self.assertEqual(self.config.copy(), previous)
