# References

A component tied to a paper declares it in its manifest, `.theta_component.json`:

```json
"references": [
  {
    "title": "Conservative Q-Learning for Offline Reinforcement Learning",
    "authors": ["Aviral Kumar", "Aurick Zhou", "George Tucker", "Sergey Levine"],
    "venue": "Advances in Neural Information Processing Systems (NeurIPS)",
    "year": 2020,
    "doi": "10.48550/arXiv.2006.04779",
    "url": "https://arxiv.org/abs/2006.04779",
    "pdf": "https://arxiv.org/pdf/2006.04779",
    "abstract": "Effectively leveraging large, previously collected datasets in reinforcement learning…",
    "capabilities": ["example/cql"]
  }
]
```

| Field | |
| --- | --- |
| `title`, `authors`, `venue`, `year` | Required. Authors are full names in the paper's order. The venue is the journal or conference, or `arXiv` for a preprint |
| `doi` | The DOI alone, without `https://doi.org/`: the published version's, or the preprint's when there is no other |
| `url` | The paper's page. Leave it out when it is the DOI's page, which the box opens on its own |
| `pdf` | A PDF anyone can open. Leave it out when the paper is only behind a paywall |
| `abstract` | The paper's own abstract, as plain text |
| `capabilities` | The package's capability IDs the paper describes. Leave it out when it describes the whole package |

List the paper a component implements, reproduces or wraps, not everything it builds on. Unknown fields and undeclared capability IDs are rejected with the rest of the manifest. References are not part of a package's execution hash, so adding one does not change the identity recorded by runs. Hosts before SDK 3.11 reject the field: a published package that declares it needs `"compatibility": {"sdk": ">=3.11,<4"}`.

## Where they show

The **Reference** box (`frontend/reference_box.py`) shows each paper's keys as fields, with buttons for its PDF, page and BibTeX:

- at the top of a component's page in Components, for the capability its profile configures;
- in Discussion, above a figure's parameters, for every component of the figure's experiment or run and its plot component;
- on a Hub card, behind the **Reference** button.

Several papers fold to their titles: click a title's arrow to show its fields.

On the page of a component in your workspace the fields are editable. An edit is saved to the component's manifest when you leave the field, and emptying an optional field removes its key. A value the manifest rejects is marked and not saved. The fields are read-only for installed components, in Discussion and on Hub cards.

## Reading them

`src.app.api.packages` gives plugins and components the same data:

```python
from src.app.api.packages import bibtex, component_references, experiment_references

component_references("algorithm", "example/cql")   # the papers of one installed component
experiment_references(cfg)                         # a composed experiment's papers, each with `used_by`
bibtex(reference)                                  # one paper as a BibTeX entry
```

Implementation: `src/app/core/references.py`.
