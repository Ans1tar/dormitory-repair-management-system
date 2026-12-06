"""Development entry point for the M1 module."""

from app import create_app

app = create_app()


if __name__ == "__main__":
    app.run(debug=True)
