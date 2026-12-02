"""Run a successful Feedroom CLI command and read the JSON it prints."""

from contextlib import redirect_stdout
from io import StringIO
import json

from feedroom.cli import main


def cli_json(*args):
    with redirect_stdout(StringIO()) as output:
        if main(list(args)) != 0:
            raise AssertionError(f"Feedroom command failed: {args}")
    return json.loads(output.getvalue())
