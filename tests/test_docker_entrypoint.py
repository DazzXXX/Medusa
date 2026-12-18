# coding=utf-8
"""Tests for the Docker entrypoint script."""
from __future__ import unicode_literals

import os
import re

ENTRYPOINT = os.path.join(os.path.dirname(__file__), '..', 'runscripts', 'init.docker')


def _launch_lines():
    with open(ENTRYPOINT) as handle:
        return [line.strip() for line in handle if 'start.py' in line and not line.strip().startswith('#')]


def test_every_launch_replaces_the_shell():
    """Medusa must become PID 1 so `docker stop` (SIGTERM) shuts it down cleanly."""
    lines = _launch_lines()

    assert lines
    for line in lines:
        assert re.match(r'^exec\s', line), line
