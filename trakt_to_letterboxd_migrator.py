#!/usr/bin/env python3
"""Backwards-compatible CLI entrypoint for the Trakt.tv to Letterboxd migrator."""

from __future__ import annotations

from trakt_to_letterboxd.cli import main

if __name__ == "__main__":
    main()
