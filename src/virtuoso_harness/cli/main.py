"""The vh command-line entry point."""

import argparse

from .commands import connect, runtime
from .formatters import emit


def main(argv: list[str] | None = None) -> int:
    options = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    output = options.add_mutually_exclusive_group()
    output.add_argument("--human", action="store_true", help="Show a readable summary")
    output.add_argument("--json", dest="human", action="store_false", help="Use JSON (default)")
    options.add_argument("--profile", help="Local session name (default: default)")
    parser = argparse.ArgumentParser(
        prog="vh",
        parents=[options],
        description=(
            "Virtuoso Harness (vh) is a command-line client for headless Cadence workflows. "
            "Use a local or SSH-connected project daemon to inspect and edit Virtuoso designs, "
            "run Spectre or OCEAN jobs, and query simulation results."
        ),
        epilog=(
            "Check the selected project with 'vh daemon status'. "
            "Add --help to any command for its arguments, e.g. 'vh sim run --help'."
        ),
    )
    commands = parser.add_subparsers(required=True)
    connect.register(commands, options)
    runtime.register(commands, options)
    args = parser.parse_args(argv, namespace=argparse.Namespace(profile="default", human=False))
    return emit(args.run(args), args.human)
