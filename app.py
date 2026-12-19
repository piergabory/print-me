#!/usr/bin/env python3
"""Start the single-process print service."""

from printer.config import HOST, PORT
from printer.web import Handler, Server

if __name__ == "__main__":
    Server((HOST, PORT), Handler).serve_forever()
