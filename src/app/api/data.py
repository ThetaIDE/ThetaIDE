"""Data module providers and offline datasets.

    ``BaseDataModule``       base interface of data module capabilities.
    ``register_datamodule``  decorator registering a data module class under one or more names.
    ``DatasetReader``        reader for existing Theta offline datasets.
    ``TransitionReader``     reader for ``theta.transitions/v1`` datasets.
    ``TransitionWriter``     records a run's transitions as a ``theta.transitions/v1`` dataset.
    ``dataset_dir(artifacts)``
                             where a run's dataset lives, given the run's artifact directory.
    ``read_manifest(path)``  a complete dataset's manifest.
    ``TRANSITIONS_CONTRACT`` the contract name, ``theta.transitions/v1``.
    ``loader_selection(cfg, "data_module", method=None, paths=)``
                             the normalized data module selection and where it came from.
    ``resolve_dataset_for_method(method_name, method_cfg, cfg, paths=)``
                             the dataset file a method reads, anchored to the workspace.
"""
from ._exports import lazy_exports

_EXPORTS = {
    "BaseDataModule": "src.app.core.interfaces:BaseDataModule",
    "register_datamodule": "src.app.core.datamodule_registry:register_datamodule",
    "DatasetReader": "src.app.dataset_utils:DatasetReader",
    "TransitionReader": "src.app.transition_datasets:TransitionReader",
    "TransitionWriter": "src.app.transition_datasets:TransitionWriter",
    "dataset_dir": "src.app.transition_datasets:dataset_dir",
    "read_manifest": "src.app.transition_datasets:read_manifest",
    "TRANSITIONS_CONTRACT": "src.app.transition_datasets:TRANSITIONS_CONTRACT",
    "loader_selection": "src.app.core.data_loaders:loader_selection",
    "resolve_dataset_for_method": "src.app.pipeline.datasets:resolve_dataset_for_method",
}
__all__ = sorted(_EXPORTS)
__getattr__, __dir__ = lazy_exports(__name__, _EXPORTS)
