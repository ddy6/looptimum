# Engineering workflow

## Released baseline and Ax/BoTorch development

- Follow the native Ax/BoTorch development plan in the workspace's private
  documentation. Keep private planning material outside this public repository.
- The published baseline is GitHub tag `v1.1.0`; see its release notes and
  `docs/release-guide.md`. Preserve published tags and release identities.
  A future release needs its own version decision, compatibility, migration,
  documentation and exact-source release checks before publication.
- The Core engineering lead may stage and commit verified changes for an
  assigned Core slice and push those commits to the configured upstream branch
  without a separate operator handoff. Check the staged diff and outgoing
  commits for unrelated work before pushing. Report the commit and branch at
  handoff. Release tags and publication require separate operator authorization.
- Preserve existing proxy/direct-BoTorch defaults and evaluator contracts
  while introducing optional Ax support. Keep the ordinary environment lean.
- Run type checks in the dev-only environment described in
  [type safety](docs/type-safety.md). Keep the Ax CPU profile and portable
  requirements synchronized. Dependency updates require fresh hashed wheelhouses,
  `pip check`, model generation/restart and all four supported OS/Python lanes.
  Preserve the six-version runtime snapshot guard independently of the full
  installation receipt.
- Follow [the release procedure](docs/release-guide.md) for package, wheel,
  version and exact-commit CI checks before publishing.

## Long-running processes

Finish independent edits before launching long checks. If a check returns an
active session, immediately report its original handle, log location, and a useful
polling interval, then pause for the user's command. Keep completed, running and
unrun checks distinct. Avoid background monitors, scheduled polling and repeated
sleeps. Active waiting is limited to approximately three minutes.

## Website workflow

- The [website](https://looptimum.io/) builds and publishes from a separate
  repository. Maintain the public case-study data and figures under
  [docs/examples](docs/examples/README.md). Do not launch a local worker/preview
  server or publish through Cloudflare for this work. Static builds and
  source/artifact checks are allowed.
