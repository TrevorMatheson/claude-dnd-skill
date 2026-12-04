"""python -m talecast_web                 run the site (0.0.0.0:5000 by default)
python -m talecast_web reset-password EMAIL [--password-stdin]
                                    set a new password for an account (D7)
python -m talecast_web import-campaigns --owner EMAIL
                                    import the campaign folders that have no
                                    record yet and give every imported
                                    campaign to that account (D14)
"""
import argparse
import getpass
import sys

from . import create_app


def _run(_args) -> int:
    app = create_app()
    app.run(host=app.config["MYDM_HOST"], port=int(app.config["MYDM_PORT"]),
            threaded=True, use_reloader=False)
    return 0


def _reset_password(args) -> int:
    from .auth import MIN_PASSWORD, reset_password

    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("New password: ")
        if getpass.getpass("Again: ") != password:
            print("The two passwords don't match. Nothing changed.", file=sys.stderr)
            return 1
    if len(password) < MIN_PASSWORD:
        print(f"Use a password of at least {MIN_PASSWORD} characters. Nothing changed.",
              file=sys.stderr)
        return 1
    app = create_app()
    try:
        if not reset_password(app, args.email, password):
            print(f"No account with the email {args.email}.", file=sys.stderr)
            return 2
    finally:
        app.config["MYDM_ENGINE"].dispose()
    print(f"Password changed for {args.email}.")
    return 0


def _import_campaigns(args) -> int:
    from .auth import find_user, normalise_email
    from .campaigns import importer

    email = normalise_email(args.owner)
    app = create_app()
    try:
        with app.extensions["talecast_sessions"]() as s:
            user = find_user(s, email)
            uid = user.id if user else None
        if uid is None:
            print(f"No account with the email {args.owner.strip()}. Nothing changed.",
                  file=sys.stderr)
            return 2
        count = importer.assign(app, uid)
    finally:
        app.config["MYDM_ENGINE"].dispose()
    print(f"{email} now owns {count} imported campaign{'' if count == 1 else 's'}.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m talecast_web")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="run the site (the default)")
    reset = sub.add_parser("reset-password", help="set a new password for an account")
    reset.add_argument("email")
    reset.add_argument("--password-stdin", action="store_true",
                       help="read the new password from one line of stdin")
    imp = sub.add_parser("import-campaigns",
                         help="import existing campaign folders for an account")
    imp.add_argument("--owner", required=True, metavar="EMAIL",
                     help="the account that owns every imported campaign")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.command == "reset-password":
        return _reset_password(args)
    if args.command == "import-campaigns":
        return _import_campaigns(args)
    return _run(args)


if __name__ == "__main__":
    sys.exit(main())
