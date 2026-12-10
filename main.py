"""Punto de entrada que Homedroid arranca por defecto (.venv/bin/python main.py)."""

import sys

from ticket_monitor.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
