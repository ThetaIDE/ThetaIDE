"""Queue automatic batch submissions and open interactive launches in the terminal."""
import sys

from PyQt6.QtWidgets import QApplication, QVBoxLayout, QMessageBox, QPushButton, QWidget
from src.app.workspace import WorkspacePaths
from src.app.sites import transfer


def launch(window, *, queue_only=False, overrides=(), done=None):
    from src.app.sites import site_name
    if not getattr(window, 'compose_valid', False):
        error = getattr(window, 'compose_error', None) or 'Resolve experiment validation errors before launching.'
        if done:
            done(None, error)
        else:
            QMessageBox.warning(window, 'Site launch', error)
        return
    try:
        paths = window.workspace_paths
        site = site_name(window.composed_config)
        experiment = window.current_experiment
        viewer = getattr(window, 'config_viewer', None)
        if viewer and viewer.is_dirty and not viewer.save_to_disk(show_error=True):
            if done:
                done(None, 'Could not save experiment configuration')
            return
        from src.app.core.contributions import ContributionRegistry
        from src.app.core.provider_catalog import get_catalog
        from src.app.sites.scheduler_api import get_scheduler, scheduler_selector
        cfg = window.composed_config
        selected = get_catalog(paths).resolve('scheduler', scheduler_selector(cfg=cfg))
        if selected is None or not any(
            (item.package, item.capability) == selected
            for item in ContributionRegistry(paths).contributions('commands.site', config=cfg)
        ):
            raise ValueError('The selected site provider is unavailable, disabled or needs configuration')
        provider = get_scheduler(cfg=cfg, paths=paths)
        from src.app.sites.detached import batch_shell
        if batch_shell(cfg['site']):
            def accepted(result, error):
                if error:
                    QMessageBox.warning(window, 'Site launch', error)
                else:
                    window.statusBar().showMessage(f"Queued {experiment} · {result['ticket']}", 7000)
                if done:
                    done(result, error)
            window.jobs.submit_command('site_launch', site, experiment, list(overrides), start=not queue_only, done=accepted)
            return
        if queue_only:
            raise ValueError('This site requires an interactive launch from Run')
        if not callable(getattr(provider, 'launch_in_terminal', None)):
            raise ValueError('The selected scheduler does not support launching in a terminal')
        copy_command = getattr(provider, 'submission_command', None)
        if callable(copy_command):
            config = transfer.connection(paths.root, site)
            QApplication.clipboard().setText(copy_command(config, experiment, site))
        command = [sys.executable, '-u', '-m', 'src.app.sites', 'launch', '--root', str(paths.root),
                   site, '--experiment', experiment]
        terminal = window.terminal_panel.new_shell(command=command, cwd=str(paths.root), one_shot=True)
        window.tabs.setCurrentWidget(window.terminal_panel)
        terminal.focus_terminal()
    except Exception as exc:
        if done:
            done(None, str(exc))
        else:
            QMessageBox.warning(window, 'Site launch', str(exc))


def SiteSetup(parent=None, *, workspace=None):
    """API-1 constructor name for site setup: the host's `settings.site` contribution slot.

    Installed, enabled scheduler components mount their own setup widgets here; with none
    installed the slot is empty. No scheduler is selected by ID.
    """
    from .extension_settings import ExtensionSettings
    return ExtensionSettings('settings.site', parent, workspace=workspace)
