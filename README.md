# ThetaIDE

[![CI](https://github.com/ThetaIDE/ThetaIDE/actions/workflows/ci.yml/badge.svg)](https://github.com/ThetaIDE/ThetaIDE/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE.md)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/downloads/)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.23537094.svg)](https://doi.org/10.5281/zenodo.23537094)

**A desktop research environment for machine learning. Configure experiments, watch them train, compare
results and write them up, all in one place.**

### → [Install ThetaIDE](docs/guides/INSTALL.md): one `pip install`, then `theta-ide`.

<table>
  <tr>
    <td width="33%" valign="top">
      <a href="docs/assets/screenshots/experiment.png"><img src="docs/assets/screenshots/experiment.png" alt="Configure experiments, not scripts"></a>
      <p><b>Configure experiments, not scripts</b><br>Every parameter an algorithm, model or environment declares becomes a form, checked as you type.</p>
    </td>
    <td width="33%" valign="top">
      <a href="docs/assets/screenshots/sweep.png"><img src="docs/assets/screenshots/sweep.png" alt="Sweep any setting"></a>
      <p><b>Sweep any setting</b><br>Turn a parameter into a search range and Theta runs the study for you.</p>
    </td>
    <td width="33%" valign="top">
      <a href="docs/assets/screenshots/monitor.png"><img src="docs/assets/screenshots/monitor.png" alt="Watch runs live"></a>
      <p><b>Watch runs live</b><br>Seeds train in parallel and metrics stream in. Runs keep going when you close the app, locally or on Slurm.</p>
    </td>
  </tr>
  <tr>
    <td width="33%" valign="top">
      <a href="docs/assets/screenshots/results.png"><img src="docs/assets/screenshots/results.png" alt="Compare results"></a>
      <p><b>Compare results</b><br>Every run, method and seed with its curves, files and exact config.</p>
    </td>
    <td width="33%" valign="top">
      <a href="docs/assets/screenshots/discussion.png"><img src="docs/assets/screenshots/discussion.png" alt="Discuss what you found"></a>
      <p><b>Discuss what you found</b><br>Publication-ready figures with your notes beside them, and LaTeX reports with a live PDF preview.</p>
    </td>
    <td width="33%" valign="top">
      <a href="docs/assets/screenshots/arxiv.png"><img src="docs/assets/screenshots/arxiv.png" alt="Keep the literature close"></a>
      <p><b>Keep the literature close</b><br>Search arXiv, browse Zotero and keep project notes in one knowledge base.</p>
    </td>
  </tr>
  <tr>
    <td width="33%" valign="top">
      <a href="docs/assets/screenshots/hub.png"><img src="docs/assets/screenshots/hub.png" alt="Share your work"></a>
      <p><b>Share your work</b><br>Install components and whole experiments from the Theta Hub, export your own and send Theta links.</p>
    </td>
    <td width="33%" valign="top">
      <a href="docs/assets/screenshots/themes.png"><img src="docs/assets/screenshots/themes.png" alt="Make it yours"></a>
      <p><b>Make it yours</b><br>Fourteen Greek-god themes, light and dark, plus classics. Each screenshot uses a different one.</p>
    </td>
  </tr>
</table>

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
