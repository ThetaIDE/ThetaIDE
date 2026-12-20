"""Hydra discovery adapter for the host's source-aware config resolver."""
from hydra.plugins.config_source import ConfigSource, ConfigResult
from hydra.core.object_type import ObjectType
from omegaconf import OmegaConf

from src.app.config_resolution import (
    composition_source,
    experiment_config,
    internal_config,
    register_results_resolver,
    resolver_from_uri,
)
from hydra.plugins.search_path_plugin import SearchPathPlugin

# Hydra imports this module during plugin discovery, before it resolves run and sweep dirs.
register_results_resolver()


class ThetaSearchPath(SearchPathPlugin):
    def manipulate_search_path(self, search_path):
        source = composition_source()
        if source is not None:
            search_path.prepend(provider="theta", path=source)


class ThetaConfigSource(ConfigSource):
    @staticmethod
    def scheme():
        return "theta"

    def __init__(self, provider, path):
        super().__init__(provider, path)
        self.resolver = resolver_from_uri(self.path)

    def load_config(self, config_path):
        selector = internal_config(config_path) or config_path
        resolved = self.resolver.resolve(selector, required=True)
        text = resolved.file.read_text(encoding="utf-8")
        config = OmegaConf.create(text)
        if str(selector).startswith("experiment/"):
            config = experiment_config(self.resolver, config_path, config)
        return ConfigResult(config=config, path=self.full_path(), provider=self.provider,
                            header=self._get_header_dict(text))

    def is_config(self, config_path):
        if not config_path:
            return False
        return self.resolver.resolve(internal_config(config_path) or config_path) is not None

    def is_group(self, config_path):
        config_path = internal_config(config_path) or config_path
        prefix = config_path.rstrip("/") + "/" if config_path else ""
        return any(name.startswith(prefix) for name in self.resolver.selectors())

    def available(self):
        return True

    def list(self, config_path, results_filter):
        config_path = internal_config(config_path) or config_path
        prefix = config_path.rstrip("/") + "/" if config_path else ""
        results = set()
        for name in self.resolver.selectors():
            if not name.startswith(prefix):
                continue
            child = name[len(prefix):]
            if "/" in child:
                if results_filter in (None, ObjectType.GROUP): results.add(child.split("/", 1)[0])
            elif results_filter in (None, ObjectType.CONFIG):
                results.add(child.rsplit(".", 1)[0])
        return sorted(results)
