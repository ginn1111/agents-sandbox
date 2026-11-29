"""Command line entry point for `agent-sandbox` and `asb` (SPEC §3, ADR-0011).

Parses commands and drives Docker only through the `docker` CLI wrapper in runtime.py (argument lists, never shell
strings). Optional capabilities are enabled by their own commands, never by `up` (ADR-0013)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import host_browser, host_services
from .config import ConfigError, load_config
from .netguard import IMAGE as NETGUARD_IMAGE
from .herdr import install_integrations
from .kanban import ensure_board
from .masks import MaskError
from . import portal_cli, portals
from .plan import IMAGE, plan, session_name
from .portal_runtime import teardown_all
from .render import render
from .runtime import Docker, DockerError
from . import update as update_cmd
from .unmasked import attach_warnings
from .workspace import WorkspaceError, resolve_workspace

IMAGE_CONTEXT = Path(__file__).parent / "images" / "agent"
NETGUARD_CONTEXT = Path(__file__).parent / "images" / "netguard"
PORTAL_CONTEXT = Path(__file__).parent / "images" / "portal"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="asb", description="Run AI coding agents confined to one Workspace.")
    sub = p.add_subparsers(dest="command", required=True)
    for name, help_ in (("up", "start the Session for a Workspace"),
                        ("attach", "open herdr, the Watcher, in the Session (starts it if needed)"),
                        ("down", "stop and remove the Session"),
                        ("check", "show the plan without starting anything")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("dir", nargs="?", default=None, metavar="DIR")
        if name == "check":
            s.add_argument("--json", action="store_true", help="emit the plan as JSON")
        if name in ("up", "attach", "check"):
            s.add_argument("--offline", action="store_true", help="no network at all")
            host_browser.add_flag(s)
    portal_cli.add_parser(sub)
    sub.add_parser("ls", help="list running Sessions")
    d = sub.add_parser("doctor", help="check the local environment and whether each Host Service answers")
    d.add_argument("dir", nargs="?", default=None, metavar="DIR")
    host_browser.add_flag(d)
    br = sub.add_parser("browser", help="enable or disable the Host Browser (host Chrome) in the running Session")
    br.add_argument("action", choices=("enable", "disable"))
    br.add_argument("dir", nargs="?", default=None, metavar="DIR")
    br.add_argument("--offline", action="store_true", help="the Session was started with --offline")
    host_browser.add_flag(br)
    sv = sub.add_parser("service", help="enable or disable one configured Host Service in the running Session")
    sv.add_argument("action", choices=("enable", "disable"))
    sv.add_argument("name")
    sv.add_argument("dir", nargs="?", default=None, metavar="DIR")
    sub.add_parser("build", help="build the agent, Netguard, and portal images")
    update_cmd.add_parser(sub)
    return p


def _plan_for(args):
    ws = resolve_workspace(args.dir)
    cli = {"offline": True} if getattr(args, "offline", False) else {}
    cli.update(host_browser.cli_options(args))
    return plan(ws, load_config(ws, cli=cli or None))


def _ensure_up(docker: Docker, p, out) -> bool:
    if p.errors:  # blocked plan (e.g. a Secret file that cannot be masked): never touch Docker
        raise MaskError("; ".join(p.errors))
    if docker.is_running(p.container_name):
        if p.netguard_name and not docker.container_running(p.netguard_name):
            raise DockerError(
                f"Session {p.container_name} is running but its Netguard {p.netguard_name} has stopped, "
                "so the Session has no network; run `asb down` and then `asb up`")
        print(f"Session already running: {p.container_name} ({p.workspace})", file=out)
        return False
    teardown_all(docker, p)  # publishers and Portal networks a crashed Session left behind
    docker.start(p)
    ensure_board(docker, p)  # this Workspace's Hermes Kanban board (ADR-0020)
    print(f"Session started: {p.container_name} ({p.workspace})", file=out)
    return True


def _doctor_browser(docker: Docker, args) -> None:
    """The Host Browser launch command and state. The command is printed even without a usable Workspace."""
    try:
        p = _plan_for(argparse.Namespace(dir=args.dir, host_browser=getattr(args, "host_browser", False)))
    except (WorkspaceError, ConfigError):  # reported by _doctor_services when it matters
        p = None
    for level, text in host_browser.doctor_lines(docker, p):
        print(f"{level:<4} {text}" if level else text)


def _browser(docker: Docker, args) -> None:
    if args.action == "enable":
        for line in host_browser.enable_lines(host_browser.enable(docker, _plan_for(args))):
            print(line)
    else:
        host_browser.disable(docker, session_name(resolve_workspace(args.dir)))
        print("Host Browser disabled")


def _doctor_services(docker: Docker, directory: str | None) -> None:
    """Report whether each configured Host Service answers. Needs a Workspace; skipped without one."""
    try:
        p = _plan_for(argparse.Namespace(dir=directory))
    except WorkspaceError as e:
        if directory is not None:  # no usable Workspace in the current directory is normal; an explicit DIR is not
            print(f"FAIL Host Services: {e}")
        return
    except ConfigError as e:
        print(f"FAIL Host Services: {e}")
        return
    for level, text in host_services.doctor_lines(docker, p):
        print(f"{level:<4} {text}")


def _service(docker: Docker, args) -> None:
    p = _plan_for(args)
    if args.action == "enable":
        e = host_services.enable(docker, p, args.name)
        print(f"Host Service enabled: {e['name']} {e['host']}:{e['port']} "
              f"(until `asb service disable {e['name']}` or `asb down`)")
    else:
        host_services.disable(docker, p, args.name)
        print(f"Host Service disabled: {args.name}")


def _doctor(docker: Docker, directory: str | None = None, args=None) -> int:
    ok = True
    v = sys.version_info
    py_ok = v >= (3, 11)
    print(f"{'ok  ' if py_ok else 'FAIL'} Python {v.major}.{v.minor}.{v.micro} (3.11+ required)")
    ok &= py_ok
    try:
        docker.run("version", "--format", "{{.Server.Version}}")
        docker.require_daemon()
        print("ok   Docker daemon reachable")
        for label, image in (("agent", IMAGE), ("Netguard", NETGUARD_IMAGE)):
            has_image = docker.has_image(image)
            print(f"{'ok  ' if has_image else 'FAIL'} {label} image {image}" + ("" if has_image else " missing; run `asb build`"))
            ok &= has_image
        # Only Portals need this one, so a missing image is a warning, not a failure.
        has_portal = docker.has_image(portals.IMAGE)
        print(f"{'ok  ' if has_portal else 'warn'} Portal image {portals.IMAGE}" + ("" if has_portal else " missing; run `asb build` to use Portals"))
    except DockerError as e:
        print(f"FAIL Docker: {e}")
        ok = False
    _doctor_services(docker, directory)
    _doctor_browser(docker, args or argparse.Namespace(dir=directory))
    return 0 if ok else 1


def main(argv: list[str] | None = None, *, docker: list[str] | None = None, runner=None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "update":
        update_cmd.check_args(parser, args)
    d = Docker(docker)
    try:
        if args.command == "check":
            p = _plan_for(args)
            print(json.dumps(p.to_dict(), indent=2) if args.json else render(p))
            return 0 if p.result == "Ready" else 1
        elif args.command == "up":
            p = _plan_for(args)
            if _ensure_up(d, p, sys.stdout):
                install_integrations(d, p)
            portal_cli.print_available(p, sys.stdout)
            host_browser.print_available(p, sys.stderr)
        elif args.command == "attach":
            p = _plan_for(args)
            if _ensure_up(d, p, sys.stdout):
                install_integrations(d, p)
            else:  # an older Session: Secret files may have appeared since `up`
                for w in attach_warnings(d, p):
                    print(f"warning: {w}", file=sys.stderr)
            host_browser.print_available(p, sys.stderr)
            return d.attach(p.container_name)
        elif args.command == "down":
            p = _plan_for(args)
            was_running = d.is_running(p.container_name)
            teardown_all(d, p)  # unpublish every Portal and release its host port first
            d.stop(p)  # the Session, then its Netguard (also removes a leftover Netguard)
            print(f"Session removed: {p.container_name}" if was_running else f"Session not running: {p.container_name}")
        elif args.command == "ls":
            rows = d.running_sessions()
            if not rows:
                print("No running Sessions")
            for name, ws in rows:
                print(f"{name}\t{ws}")
                portal_cli.print_active(d, name, sys.stdout)
        elif args.command == "portal":
            return portal_cli.run_portal(args, d, _plan_for(args), sys.stdout)
        elif args.command == "doctor":
            return _doctor(d, args.dir, args)
        elif args.command == "browser":
            _browser(d, args)
        elif args.command == "service":
            _service(d, args)
        elif args.command == "update":
            return update_cmd.run_update(args, d, runner)
        elif args.command == "build":
            d.build(IMAGE_CONTEXT)
            print(f"Built {IMAGE}")
            d.build(NETGUARD_CONTEXT, NETGUARD_IMAGE)
            print(f"Built {NETGUARD_IMAGE}")
            d.build(PORTAL_CONTEXT, portals.IMAGE)
            print(f"Built {portals.IMAGE}")
    except (WorkspaceError, ConfigError, DockerError, MaskError, host_services.ServiceError, portals.PortalError,
            host_browser.BrowserError, update_cmd.UpdateError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
