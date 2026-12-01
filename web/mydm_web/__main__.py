"""python -m mydm_web  — run the site (0.0.0.0:5000 by default)."""
import sys

from . import create_app


def main(argv=None) -> int:
    app = create_app()
    app.run(host=app.config["MYDM_HOST"], port=int(app.config["MYDM_PORT"]),
            threaded=True, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
