"""python -m mydm_web                 run the site (0.0.0.0:5000 by default)
python -m mydm_web reset-password EMAIL [--password-stdin]
                                    set a new password for an account (D7)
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mydm_web")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="run the site (the default)")
    reset = sub.add_parser("reset-password", help="set a new password for an account")
    reset.add_argument("email")
    reset.add_argument("--password-stdin", action="store_true",
                       help="read the new password from one line of stdin")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.command == "reset-password":
        return _reset_password(args)
    return _run(args)


if __name__ == "__main__":
    sys.exit(main())
