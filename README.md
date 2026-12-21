# ThetaIDE

[![CI](https://github.com/ThetaIDE/ThetaIDE/actions/workflows/ci.yml/badge.svg)](https://github.com/ThetaIDE/ThetaIDE/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE.md)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/downloads/)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.23537094.svg)](https://doi.org/10.5281/zenodo.23537094)

**A desktop research environment for machine learning. Configure experiments, watch them train, compare
results and write them up, all in one place.**

### → [Install ThetaIDE](docs/guides/INSTALL.md): one `pip install`, then `theta-ide`.

![An experiment comparing PPO, A2C and DQN, every parameter in a validated form](docs/assets/screenshots/experiment.png)

## Configure experiments, not scripts

Pick an algorithm, a model and an environment, and every parameter they declare appears as a form that is
checked as you type. Groups share defaults, methods run side by side on matched seeds, and any setting can
become a sweep range.

![A hyperparameter sweep over DQN's learning rate, discount and exploration](docs/assets/screenshots/sweep.png)

## Watch every run live

Queue experiments and watch each metric stream in as seeds train in parallel. Runs keep going when you close
the app, on your machine or on a Slurm cluster.

![Live training curves in the Monitor](docs/assets/screenshots/monitor.png)

## Compare results

Every run, method and seed of an experiment, with its curves, files and exact config.

![Results for three methods over three seeds](docs/assets/screenshots/results.png)

## Discuss what you found

Turn results into publication-ready figures, write your interpretation beside each one, and build LaTeX
reports and slides that include them, with a live PDF preview.

![A learning-curve figure with its discussion](docs/assets/screenshots/discussion.png)

## Keep the literature next to your results

Search arXiv, browse your Zotero collections and keep project notes in one knowledge base. The arXiv and
Zotero plugins install from the Hub.

![Searching arXiv from the knowledge base](docs/assets/screenshots/arxiv.png)

## Share your work

Install algorithms, models, environments and whole experiments from the **Theta Hub** in one click.
Export your own as a package anyone can install, and send Theta links that open a figure, report or run file.

![The Theta Hub](docs/assets/screenshots/hub.png)

## Make it yours

Fourteen themes named for the Greek gods, light and dark, alongside classics like Nord and Dracula, or build
your own. Every screenshot above uses a different Greek theme.

![The theme gallery](docs/assets/screenshots/themes.png)

## Learn more

- [Install](docs/guides/INSTALL.md) and [run your first experiment](docs/guides/FIRST_EXPERIMENT.md).
  Inside the app, press **F1** for the documentation and **Ctrl+Space** to find any panel or command.
- [Command line](docs/guides/COMMAND_LINE.md): everything the app does, from the terminal (`theta --help`).
- [Write your own components](docs/guides/COMPONENT_DEVELOPMENT.md), [run on a cluster](docs/guides/CLUSTER_JOBS.md),
  [write discussions](docs/guides/DISCUSSION.md).
- [All documentation](docs/README.md) and the [contributor guide](CONTRIBUTING.md).

## License

MIT. See [LICENSE.md](LICENSE.md). ThetaIDE depends on PyQt6, which is GPL-3.0-only, so a *distributed* build
carries obligations the MIT licence alone does not cover. Every dependency and its licence is listed in
[THIRD_PARTY_LIBRARIES.md](docs/reference/THIRD_PARTY_LIBRARIES.md). Participation is governed by our
[Code of Conduct](CODE-OF-CONDUCT.md).
