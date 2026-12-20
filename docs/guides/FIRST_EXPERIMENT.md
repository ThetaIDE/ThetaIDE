# Run your first experiment

## Open a workspace

Follow the [installation guide](INSTALL.md) if you haven't set up ThetaIDE yet. Run `theta-ide`,
choose **File → Open Workspace…**, and select an empty folder outside the ThetaIDE checkout.
Confirm creation to use that folder for your experiments and results.

## Install and run the example

1. Open the [Component Hub](INSTALL.md#4-install-components) from **Components** using the globe button.
   Install **Theta Validation Suite**. Its **ThetaIDE Basics** dependency supplies the CartPole
   environment, SB3 algorithms, and network models.
2. In [Experiment](../reference/CONFIG_TABS.md), open `theta_validation/success/online_smoke`.
   Wait for validation, then press **F5** to queue and run it.

## Follow the run

Watch training in [Monitor](../reference/MONITOR_CONTRACT.md). After it finishes, open
[Results](../reference/RESULT_STORAGE.md) to inspect the recorded metrics and run files.
Use **Ctrl+Space** to find either pane if it is hidden.
