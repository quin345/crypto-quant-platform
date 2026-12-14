# Data model and data architecture: personal portfolio

Documentation of how the trades and transactions data is modelled and moved. It covers the existing portfolio track (SPEC-002) and
the additions of SPEC-003.

| Document | Level | Answers |
| --- | --- | --- |
| [DATA-ARCHITECTURE.md](DATA-ARCHITECTURE.md) | Architecture | Layers, data flow, components, time model, idempotency, completeness, security, technology stack, evolution path |
| [CONCEPTUAL.md](CONCEPTUAL.md) | Conceptual | The business entities and their relationships, with an ERD |
| [LOGICAL.md](LOGICAL.md) | Logical | Identifiers, attributes, relationships and rules per entity, with a keyed ERD and the enumerations |
| [PHYSICAL.md](PHYSICAL.md) | Physical | File layout, raw and Parquet formats, type mapping, write and rebuild rules, permissions |

Read them in that order. Each entity in CONCEPTUAL.md appears in LOGICAL.md under the same name, and each logical entity is mapped to a
file in PHYSICAL.md.

## Status

- The row types, file layout and write rules described as existing are read from the code at the time of writing (commit `1a094a4` of
  the portfolio track).
- SPEC-003 additions are marked **(SPEC-003)**. The derived export file names are final (`reports/trades_<table>.csv|parquet`, see
  PHYSICAL.md §5); the column lists are in the row types of `metrics/` and `model.py`, which win over this documentation.
- Where this documentation and `src/portfolio/types.py` disagree, the code is right and the documentation is wrong: fix the
  documentation.

## Keeping it current

Change an entity, a key or a file in this order: spec, then these documents, then the code and its tests. A change to a row type in
`types.py` needs the SPEC-002 contract change process first.
