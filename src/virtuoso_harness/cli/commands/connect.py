"""Choose a target by OpenSSH alias or the reserved name 'local'."""

from ...transport.session import connect


def register(commands, options):
    parser = commands.add_parser("connect", parents=[options], help="Connect to a vh server")
    parser.add_argument("host", metavar="HOST", help="'local' or an OpenSSH destination")
    parser.add_argument("--work-dir", metavar="DIR", help="Project directory on the target")
    parser.set_defaults(run=lambda args: connect(args.host, args.work_dir, args.profile))
