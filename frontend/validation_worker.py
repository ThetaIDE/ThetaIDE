"""Private validation worker; no QApplication and no training job ownership."""
import json
from pathlib import Path
import sys


def main():
    from src.app.core.provider_discovery import provider_discovery_snapshot
    from src.app.core.provider_loader import invalidate
    from src.app.file_revisions import FileMemo
    from src.app.workspace import WorkspacePaths
    from src.app.services import configure_workspace, config_service
    from src.app.services.config_service import LaunchError

    paths = WorkspacePaths.for_process()
    configure_workspace(paths)
    providers = None
    provider_files: FileMemo = {}
    config_files: FileMemo = {}
    for line in sys.stdin:
        request = json.loads(line)
        try:
            # Provider edits, installs and uninstalls must be visible without restarting the
            # desktop. Re-importing providers costs more than a whole check, so it happens only
            # when their inputs changed; config edits alone never need it. Third-party
            # dependencies stay warm in sys.modules either way.
            with provider_discovery_snapshot():
                current = config_service.provider_fingerprint(paths, memo=provider_files)
                if current != providers:
                    invalidate(paths)
                    config_service.clear_compose_cache()
                    providers = current
                operation = request["operation"]
                if operation in ("compose", "schema"):
                    revision = config_service.inputs_fingerprint(paths, providers=current, memo=config_files)
                    check = config_service.compose_report if operation == "compose" else config_service.config_schema
                    data = check(*request["args"], workspace=paths, input_revision=revision)
                elif operation == "launch":
                    experiment, overrides, overwrite, active_jobs = request["args"]
                    data = config_service.prepare_launch(experiment, overrides, overwrite=overwrite,
                                                         active_jobs=active_jobs, workspace=paths)
                else:
                    raise ValueError("Unknown validation operation")
            response = {"data": data, "error": None}
        except LaunchError as exc:
            response = {"data": None, "error": str(exc), "launch_conflict": exc.conflict}
        except Exception as exc:
            response = {"data": None, "error": str(exc).strip() or type(exc).__name__}
        reply = Path(request["reply"])
        temporary = reply.with_suffix(".tmp")
        temporary.write_text(json.dumps(response), encoding="utf-8")
        temporary.replace(reply)


if __name__ == "__main__":
    main()
