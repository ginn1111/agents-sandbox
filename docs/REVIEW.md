# Review guide: PR #23 (`ticket/review-hardening`)

For the human reviewer. The branch is about 70 commits and 11k lines over `main`. About 7k of those lines are tests, so read the source in the order below. Don't read the diff top to bottom.

Source of truth: `GLOSSARY.md`, `docs/adr/` (ADRs win over SPEC and the issue), `docs/SPEC.md`, `docs/issues/0001-agent-sandbox.md`. Use the glossary terms exactly.

## Status you must know first

- `uv run pytest -q -m "not docker"` passes: 734 passed, 82 deselected.
- **The Docker end-to-end tests (`-m docker`) have never passed.** Every ticket's Seam 2 claims, and every `docs/spikes/*.md` item, are unverified.
  - The only attempt was on Colima with 2 CPUs. `up` failed because the default `resources.cpus` is 4.
  - Before approving, run `uv run pytest -m docker` on Linux Docker and on Colima with at least 4 CPUs. Alternatively set a lower `resources.cpus`.
  - On Colima, pytest temp dirs must live under a path the VM mounts (under `$HOME`), for example `--basetemp=$HOME/...`.
- The PR is a draft for that reason. Replace each **Result:** line in `docs/spikes/` with what you saw.
- Known gaps, documented in the README and not implemented:
  - `asb shell`
  - `doctor` checks for firewall support and `host.docker.internal`
  - `asb update` does not move digest-pinned components (ADR-0023)

## Review order

Each step lists what to check. Start with the security core; the rest is plumbing around it.

### 1. The seam: `plan.py` and `render.py`

- `plan()` must stay pure: no Docker calls and no file writes.
- Check the `docker run` argv for the fixed hardening:
  - read-only root, with tmpfs on `/tmp` and `/run`
  - `--cap-drop ALL`
  - `no-new-privileges`
  - a non-root `--user`
  - `HOME=/tmp`
  - no `--privileged`, no Docker socket, no host env
- The Session uses `--network container:<netguard>`. Portal ports and `--add-host` belong on the Netguard container.
- The Netguard container is the only one that holds `NET_ADMIN`.
- `plan.LIMITS` is the honesty contract. Compare it with the README "Known limits" and with `asb check` output. A test pins the agreement.
- The Session sets a neutral git identity (`asb` / `asb@localhost`) and nothing else from the host.

### 2. Config trust: `config.py`

- ADR-0005. Project config is trusted like global config, except:
  - it cannot set `network.host_browser`;
  - it cannot set Portal secrets;
  - it cannot drop or change `{generated}` variables or the login of a built-in Portal it replaces. This was added in review, so look at `_keep_generated`.
  - it cannot put a Host Service on port 9222. That port is the Host Browser debugging port (ADR-0008/0021).
- Unknown keys are rejected, with the file and key named.
- Every rule from the project file ends up in `cfg.project_rules`, so `check` can list it.

### 3. Masking: `discovery.py`, `globs.py`, `masks.py`, `unmasked.py`

This is the part where a mistake exposes a secret.

- Discovery never reads file contents.
- Discovery never follows a link out of the Workspace.
- A symlink with a secret name masks its in-Workspace target.
- Every hard link to a matched inode is masked.
- Skip patterns are not scanned.
- `masks.py` creates empty read-only sources and checks them before and after `run`. Any failure must make `up` fail (fail closed). `verify_session_masks` inspects the real mounts.
- The tests in `test_masking_*.py` and `test_alias_masking.py` pin the edge cases.
- Judgement call: `discovery.py` masks the target of every symlink inside a masked directory, whatever the link's name. This is broader than story 30 and is recorded in ADR-0023. Confirm you want it.

### 4. Network: `netguard.py`, `images/netguard/*`, `host_services.py`

- Netguard rules are default DROP, with IPv6 off.
- DNS and Host Service exceptions come before the gateway and subnet drop.
- The Session has no network if Netguard dies.
- The Netguard service helper is the only way a Host Service is opened, and only after `asb service enable`.
- `up` opens nothing. Services and Portals start disabled (ADR-0013).
- Read ADR-0014 (Netguard runs as root with only `NET_ADMIN`) and ADR-0016 critically.
- Known and stated limit: the public internet is open over IPv4, including public addresses on the host or LAN.

### 5. Portals and Host Browser: `portals.py`, `portal_runtime.py`, `generated.py`, `host_browser.py`

- Portals publish only on `127.0.0.1:<random>`, through a per-Portal publisher (ADR-0018). They need Docker Engine 28 or newer, and the code refuses older engines.
- Generated secrets are stored per Workspace, outside the Workspace, with mode 0600.
- `asb build` builds a third image, the Portal publisher (ADR-0023).
- The CLI never starts Chrome or opens a browser. It prints commands and URLs only.
- Host Browser reaches Chrome through a Netguard helper by IP (ADR-0021).

### 6. Runtime and lifecycle: `runtime.py`, `cli.py`, `update.py`, `herdr.py`, `kanban.py`

- `runtime.py` is the only module that runs Docker. It uses argument lists, never shell strings.
- `Docker.start` removes the container if `run` fails.
- `update` must never stop Sessions or touch Agent volumes. It keeps one previous tag for rollback (ADR-0022) and hands off to the installer-managed CLI.
- Kanban board pinning is per Workspace (ADR-0020).

### 7. Image: `images/agent/*`

- `fetch-verified.sh` checks digests. Check that nothing is fetched with `latest` or piped into a shell.
- Components pinned by digest or commit: mise, uv, herdr, Plannotator, Hermes. ADR-0023 records this as an exception to ADR-0012's "always latest".
- `asb-agent` sets `HOME=/agents/<name>`, so each pane gets its own Agent volume.
- Judgement call: all Agent volumes are mounted into the one Session under one uid, so one agent can read another's login. This is a stated limit, not a fix.

### 8. Docs

- `README.md`: every command and config key must match the code.
- ADRs 0013–0023: do the decisions match what the code does? The numbering has gaps (0015, 0017, 0019).
- The spec and issue text were edited on this branch to follow ADR-0013 (for example story 62). Confirm that you're fine with those edits.

## Tests: how to read them

- Seam 1, with no Docker, is most of the suite. It calls `plan()` or `main([...], docker=...)` on temp-dir Workspaces.
- Seam 2 is the `tests/test_e2e_*.py` files. They skip without a daemon.
- The review found tests that patch internals: `Docker.run`, `os.open`, `probe_*`, `READY_*` constants. This goes against AGENTS.md ("no mocks"). They are listed as debt, not fixed. Decide whether any of them hides a real gap.

## Open items found in review and not fixed

- No `asb shell`, and no Fish or Starship in the image (SPEC §7 still promises them).
- Duplicated `READY_TIMEOUT` / `READY_POLL` constants in `runtime.py` and `portal_runtime.py`.
- `host_browser.py` imports `DockerError` locally to avoid a cycle, and `plan.py` embeds long warning prose.
- The scattered `sys.platform` reads in `plan.py`, `host_browser.py` and `host_services.py`. Only `plan()` and `doctor_lines` take an explicit `platform=`.
- AGENTS.md still says "no code yet" and "planned CLI" in places. It is stale against this branch.

## Merge checklist

- [ ] `uv run pytest -q -m "not docker"` is green
- [ ] `uv run pytest -m docker` is green on Linux Docker
- [ ] `uv run pytest -m docker` is green on Colima with 4 or more CPUs
- [ ] Each `docs/spikes/*.md` **Result:** line is filled in
- [ ] AGENTS.md updated to match what is now implemented
- [ ] Issues #3–#13 are closed as this PR merges
