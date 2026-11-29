# Pinned image components, a third Portal publisher image, and symlink targets in masked directories are masked

Three behaviours of the implementation differ from, or go beyond, what ADR-0004, ADR-0012 and ADR-0018 say on their own. This records them so the code and the decisions agree.

**Pinned components are the exception to "always latest" (ADR-0012).** The agent image Dockerfile pins mise, uv, herdr and Plannotator to a release URL plus a SHA-256 per CPU architecture, checked by `fetch-verified.sh` (download to a temporary directory, publish only if the digest matches). Hermes is pinned to a full upstream commit that the build verifies with `git rev-parse` before syncing its locked dependencies. `chrome-devtools-mcp` is pinned by version (ADR-0021). Agents installed from npm (Claude Code, Codex, OMP) and OS packages stay at latest. `asb update` rebuilds with `--no-cache --pull`, which refreshes the latest-following parts only; it does not change a pin. Moving a pin means editing the Dockerfile (version, URL and digests together), which is a source change released with a new CLI version; step 1 of `asb update` (CLI upgrade) is how users receive it. The reason is that these components are fetched as unauthenticated binaries or sources and run inside the Session, so a digest check is the only integrity control.

**`asb build` makes a third image, the Portal publisher** (`agent-sandbox-portal:latest`, pinned Alpine and socat, ADR-0018). `asb update` does not rebuild it, because it contains no agent, tool or OS package that ADR-0012 asks to track. `asb doctor` reports it as a warning, not a failure, since only Portals need it.

**Symlinks inside a masked directory are followed to their targets, and a target inside the Workspace is masked.** Discovery lists nothing from a masked directory, but it scans it to find hard links and symlinks; a symlink there whose target is a file inside the Workspace puts that target under a Mask, the same as a symlink with a Secret name elsewhere (ADR-0004). A link that leaves the Workspace is never followed.

## Considered Options

- **Track the latest of every component, including the binaries above**: rejected. No integrity check is possible beyond TLS, and an upstream change could alter what runs in the Session between two builds.
- **Pin everything, including npm agents**: rejected. It would defeat `asb update` for the agents users most want fresh (ADR-0012).
- **A versions file that `update` rewrites**: rejected. It would let an update choose a new digest without review.
- **Rebuild the publisher image in `update`**: rejected. Nothing in it follows upstream.
- **Do not scan masked directories for symlinks**: rejected. A link inside a masked directory would expose the target through the alias.

## Consequences

- Two machines with the same CLI version have the same pinned components; they can still differ in latest-following agents and OS packages.
- Updating a pinned component needs a source change and a new release of this tool.
- `asb build` takes longer by one small image and `doctor` has one more line.
- Discovery reads directory entries inside masked directories (never file contents).
