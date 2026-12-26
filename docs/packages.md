# Working with Looptimum

## Installation routes

| Route | Provides | Run it through |
| --- | --- | --- |
| Portable ordinary controller / default proxy | Complete controller, local runtime and schemas; no numerical stack | [Portable quickstart](../quickstart/README.md) |
| Portable controller with native Ax | Same controller interface plus optional numerical dependencies | [Ax CPU/offline installation](./ax-installation.md) and [backend guide](./ax-backend.md) |
| Looptimum Bridge (`looptimum-bridge`) | Standalone CLI with a bundled proxy controller for local evaluators that report a numeric score in JSON | [Bridge quickstart](https://github.com/ddy6/looptimum_bridge#install-bridge-and-check-a-saved-result) |
| `looptimum` wheel and optional extras | Preview `service` package and selected dependencies; no controller templates or installed controller CLI | [Service API preview](./service-api-preview.md) |

For direct controller use, generate the complete portable bundle from the stock
templates and keep the copied runtime, configuration, schemas and license
together. See [templates](../templates/README.md).

`pip install '.[ax]'` requests optional dependencies from a source checkout;
it does not replace the matching-target CPU wheelhouse workflow, complete hash
inventory and installation receipt in the Ax guide. Snapshot continuation
version checks and full installation provenance serve different purposes.

## Pilot support

The portable controller and preview services run in your environment. Community
support is best effort. For integration help, review the [pilot scope](../PILOT.md)
and [intake questions](../intake.md). Include requirements for identity,
access, audit logs, retention or offline deployment. Contact
[contact@looptimum.io](mailto:contact@looptimum.io) to discuss fit.
