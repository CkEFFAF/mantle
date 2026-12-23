"""Entry point for the standalone mantle device command."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import UUID

from . import VERSION
from .connection import connected_recently, run_device
from .enrollment import enroll
from .errors import AlreadyRunning, DeviceError, OperationError
from .inventory import collect_inventory, exclusions
from .launcher import BUSY, NOT_CONNECTED, RESTART, State
from .storage import Configuration
from .update import NotConnected, RestartNeeded


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mantle")
    default_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    parser.add_argument("--config-dir", type=Path, default=default_home / "mantle")
    resources = parser.add_subparsers(dest="resource", required=True)
    device = resources.add_parser("device", help="Manage this Mantle device")
    commands = device.add_subparsers(dest="command", required=True)
    enrollment = commands.add_parser("enroll", help="Enroll this device with a Mantle instance")
    enrollment.add_argument("--server", required=True)
    method = enrollment.add_mutually_exclusive_group(required=True)
    method.add_argument("--token")
    method.add_argument("--via", type=UUID, help="Jump device ID. Prompts for the token locally.")
    enrollment.add_argument("--via-port", type=int, help="Enrollment forward on target loopback")
    enrollment.add_argument("--name")
    enrollment.add_argument("--exclude", default="")
    enrollment.add_argument("--tls-ca", type=Path, help="Trust a local HTTPS CA for this instance")
    enrollment.add_argument("--yes", action="store_true", help="Accept the inventory preview")
    inventory = commands.add_parser("inventory", help="Preview locally collected inventory")
    inventory.add_argument("--exclude", default="")
    inventory.add_argument("--json", action="store_true", help="Write compact JSON")
    commands.add_parser("status", help="Show local enrollment and connection status")
    run = commands.add_parser("run", help="Connect and stay online")
    run.add_argument("--via-port", type=int)
    run.add_argument("--via-link", type=UUID)
    run.add_argument("--expected-device", type=UUID)
    jump = commands.add_parser(
        "relay", help="Manage local SSH aliases allowed to connect registered targets"
    )
    sub = jump.add_subparsers(dest="relay_action", required=True)
    prepare = sub.add_parser("prepare", help="Allow only HTTPS enrollment for 15 minutes")
    prepare.add_argument("alias")
    prepare.add_argument("--link", type=UUID, required=True)
    grant = sub.add_parser("allow")
    grant.add_argument("alias")
    grant.add_argument("--target", required=True, type=UUID)
    grant.add_argument("--port", type=int, required=True, help="Unused loopback port on the target")
    sub.add_parser("disallow").add_argument("alias")
    sub.add_parser("list")
    update = commands.add_parser("update", help="Show the client version and automatic updates")
    update.add_argument("--auto", choices=("on", "off"), help="Install new versions by themselves")
    kit = commands.add_parser("sdk", help="Run the experiment SDK, such as: sdk queue worker")
    kit.add_argument("argv", nargs=argparse.REMAINDER)
    commands.add_parser("forget", help="Remove this device's local credentials")
    allow = commands.add_parser("allow", help="Let Mantle work inside a folder on this device")
    allow.add_argument("path", type=Path, nargs="?")
    allow.add_argument(
        "--all", action="store_true", dest="everything", help="Open the whole filesystem again"
    )
    disallow = commands.add_parser("disallow", help="Stop Mantle working inside a folder")
    disallow.add_argument("path", type=Path)
    commands.add_parser("exclude", help="Hide a path from file operations").add_argument(
        "path", type=Path
    )
    commands.add_parser("unexclude", help="Remove a file exclusion").add_argument("path", type=Path)
    commands.add_parser("allowed", help="List the folders Mantle may work in")
    agent = commands.add_parser("agent", help="Configure ACP coding agents on this device")
    agent_commands = agent.add_subparsers(dest="agent_command", required=True)
    add = agent_commands.add_parser("add", help="Add an agent: NAME -- COMMAND ARGS")
    add.add_argument(
        "--no-mcp",
        action="store_true",
        help="Use a temporary .mantle/context.md for an agent without MCP",
    )
    add.add_argument("--tier", choices=("acp", "cli", "terminal"), default="acp")
    add.add_argument("--delivery", choices=("none", "branch", "patch"), default="none")
    add.add_argument("name")
    add.add_argument("argv", nargs=argparse.REMAINDER)
    agent_commands.add_parser("list", help="List configured agents and whether they are installed")
    remove = agent_commands.add_parser("remove", help="Remove a configured agent")
    remove.add_argument("name")
    served = commands.add_parser(
        "proxy", help="Let Mantle open local web services (TensorBoard, Jupyter) on ports"
    )
    proxy_commands = served.add_subparsers(dest="proxy_command", required=True)
    for name, text in (("allow", "Allow a local port"), ("disallow", "Stop allowing a port")):
        action = proxy_commands.add_parser(name, help=text)
        if name == "allow":
            action.add_argument(
                "--mounted",
                action="store_true",
                help="Keep the external view prefix for a service with a base URL",
            )
        action.add_argument("port", type=int, choices=range(1, 65536), metavar="PORT")
    proxy_commands.add_parser("list", help="List the allowed ports")
    distant = commands.add_parser(
        "remote", help="Terminal, browser and desktop sessions opened from Mantle"
    )
    remote_commands = distant.add_subparsers(dest="remote_command", required=True)
    for name, text in (("allow", "Allow one kind"), ("disallow", "Close one kind")):
        remote_commands.add_parser(name, help=text).add_argument(
            "kind", choices=("terminal", "browser", "desktop")
        )
    remote_commands.add_parser("list", help="What can be opened from Mantle")
    remote_commands.add_parser("stop", help="End every running session now")
    return parser


def _display_status(config: Configuration) -> None:
    from cryptography import x509

    enrolled = config.load()
    try:
        certificate = x509.load_pem_x509_certificate(enrolled.certificate_pem.encode("ascii"))
    except (ValueError, UnicodeError):
        raise DeviceError("The local device certificate is invalid") from None
    print(f"Device {enrolled.device_id}")
    print(f"Server {enrolled.server}")
    print(f"Certificate expires {certificate.not_valid_after_utc.isoformat()}")
    print("Online" if connected_recently(config.directory) else "Offline")


def _enroll(config: Configuration, args: argparse.Namespace) -> int:
    if (args.via is None) != (args.via_port is None) or (
        args.via_port is not None and not 1024 <= args.via_port <= 65535
    ):
        raise DeviceError("Use --via and --via-port together with an unprivileged port")
    with config.running():
        if config.path.exists():
            raise DeviceError(
                "This device is already enrolled. Run mantle device forget before enrolling it again."
            )
        excluded = exclusions(args.exclude)
        inventory = collect_inventory(excluded)
        print(json.dumps(inventory, indent=2, ensure_ascii=False))
        if not args.yes and input(
            "Send this inventory and enroll the device? [y/N] "
        ).strip().lower() not in {
            "y",
            "yes",
        }:
            return 1
        trusted = args.tls_ca.expanduser().resolve() if args.tls_ca is not None else None
        token = args.token
        if args.via is not None:
            import getpass
            import warnings

            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    token = getpass.getpass("One-time Mantle enrollment token: ").strip()
            except getpass.GetPassWarning:
                raise DeviceError("Enrollment requires a private interactive terminal") from None
            if not token:
                raise DeviceError("An enrollment token is required")
        enrolled = asyncio.run(
            enroll(
                config,
                args.server,
                token,
                via=args.via,
                via_port=args.via_port,
                name=args.name,
                inventory=inventory,
                excluded=excluded,
                tls_ca=trusted,
            )
        )
    print(f"Enrolled device {enrolled.device_id}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _arguments().parse_args(argv)
    config = Configuration(args.config_dir.expanduser())
    try:
        if args.command in ("allow", "disallow", "exclude", "unexclude", "allowed"):
            from .files import (
                allow_everything,
                allowed_roots,
                chose_folders,
                excluded_roots,
                set_allowed,
                set_excluded,
            )

        match args.command:
            case "enroll":
                return _enroll(config, args)
            case "inventory":
                snapshot = collect_inventory(exclusions(args.exclude))
                print(json.dumps(snapshot, indent=None if args.json else 2, ensure_ascii=False))
            case "status":
                _display_status(config)
            case "run":
                asyncio.run(
                    run_device(
                        config,
                        via_port=args.via_port,
                        via_link=args.via_link,
                        expected_device=args.expected_device,
                    )
                )
            case "relay":
                from . import relay

                if args.relay_action == "list":
                    for alias, port in sorted(relay.allowed(config.directory).items()):
                        print(f"{alias} {port}")
                    if permit := relay.pending(config.directory):
                        print(f"{permit.alias} enrollment only, link {permit.link}")
                elif args.relay_action == "prepare":
                    try:
                        relay.prepare(config.directory, args.alias, args.link)
                    except ValueError:
                        raise DeviceError("Use an unused SSH alias and an HTTPS gateway") from None
                    print(
                        "Enrollment forwarding allowed for 15 minutes. No remote command is enabled."
                    )
                else:
                    try:
                        relay.configure(
                            config.directory,
                            args.alias,
                            args.port if args.relay_action == "allow" else None,
                            args.target if args.relay_action == "allow" else None,
                        )
                    except ValueError:
                        raise DeviceError("Invalid relay alias or port") from None
            case "allow":
                if args.everything == (args.path is not None):
                    raise DeviceError("Name one folder, or use --all")
                if args.everything:
                    allow_everything(config.directory)
                    print("Allowed the whole filesystem")
                    return 0
                folder = args.path.expanduser().resolve()
                if not folder.is_dir():
                    raise DeviceError("Allow an existing folder")
                config.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                limited = chose_folders(config.directory)
                previous = allowed_roots(config.directory) if limited else []
                set_allowed(config.directory, [*previous, folder])
                print(f"Allowed {folder}")
                if not limited:
                    print("Other folders are now closed. Undo with: mantle device allow --all")
            case "disallow":
                folder = args.path.expanduser().resolve()
                roots = [r for r in allowed_roots(config.directory) if r != folder]
                set_allowed(config.directory, roots)
                print(f"Disallowed {folder}")
            case "exclude" | "unexclude":
                config.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                path = args.path.expanduser().resolve()
                previous = excluded_roots(config.directory)
                set_excluded(
                    config.directory,
                    [*previous, path]
                    if args.command == "exclude"
                    else [p for p in previous if p != path],
                )
                print(f"File exclusions updated for {path}")
            case "allowed":
                for root in allowed_roots(config.directory):
                    print(root)
                for root in excluded_roots(config.directory):
                    print(f"Excluded {root}")
            case "agent":
                from .acp import available_agents, configured_agents, set_agent
                from .agents import catalog, sandbox

                config.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                if args.agent_command == "add":
                    argv = [a for a in args.argv if a != "--"]
                    if not argv:
                        raise DeviceError("Give the agent's command after --")
                    if args.tier != "acp" and not sandbox.supported(argv):
                        raise DeviceError("CLI and terminal require Docker and IMAGE@sha256:DIGEST")
                    catalog.configure(config.directory, args.name, args.tier, args.delivery)
                    set_agent(config.directory, args.name, argv, mcp=not args.no_mcp)
                    print(f"Added {args.name} ({args.tier})")
                elif args.agent_command == "remove":
                    set_agent(config.directory, args.name, None)
                    catalog.configure(config.directory, args.name, "acp", "none")
                    print(f"Removed {args.name}")
                else:
                    installed = set(available_agents(config.directory))
                    for name in sorted(configured_agents(config.directory)):
                        state = "installed" if name in installed else "missing"
                        print(f"{name}\t{state}\t{catalog.profile(config.directory, name).tier}")
            case "proxy":
                from .proxy import allowed_ports, set_ports

                ports = allowed_ports(config.directory)
                if args.proxy_command == "allow":
                    set_ports(
                        config.directory, [*ports, args.port], configure=(args.port, args.mounted)
                    )
                    print(f"Mantle may open 127.0.0.1:{args.port} on this device")
                elif args.proxy_command == "disallow":
                    set_ports(config.directory, [p for p in ports if p != args.port])
                    print(f"Port {args.port} is no longer allowed")
                else:
                    for port in ports:
                        print(port)
            case "remote":
                from . import remote

                if args.remote_command == "stop":
                    remote.stop_all(config.directory)
                    print("Running sessions end within a few seconds")
                elif args.remote_command == "list":
                    for kind, state_now in remote.available(config.directory).items():
                        print(f"{kind}\t{state_now}")
                else:
                    remote.choose(config.directory, args.kind, args.remote_command == "allow")
                    print(f"{args.kind}: {remote.available(config.directory)[args.kind]}")
            case "update":
                state = State(config.directory)
                if args.auto:
                    state.write(auto=args.auto == "on")
                kept = state.read()
                print(f"Client {VERSION}")
                print(f"Automatic updates {'off' if kept.get('auto') is False else 'on'}")
                if isinstance(failed := kept.get("failed"), dict):
                    print(f"{failed.get('version')} did not work ({failed.get('reason')})")
            case "sdk":
                from . import sdk

                return sdk.command(config.directory, args.argv)
            case "forget":
                with config.running():
                    config.forget()
                print("Local device credentials removed")
    except RestartNeeded:
        return RESTART
    except (OperationError, DeviceError) as error:
        print(f"mantle device: {error}", file=sys.stderr)
        if args.command != "run":
            return 1
        return BUSY if isinstance(error, AlreadyRunning) else NOT_CONNECTED if isinstance(error, NotConnected) else 1  # fmt: skip
    except (OSError, EOFError):
        print("mantle device: the local device operation could not be completed", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    from .launcher import main as launch

    sys.exit(launch())
