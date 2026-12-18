# coding=utf-8
"""Run the real Docker entrypoint in the image's base and check which folders it takes ownership of.

Opt-in, Linux with Docker only: set MEDUSA_DOCKER_TESTS=1. The script uses absolute container
paths and busybox tools, so it cannot run faithfully on the test host itself.
"""
from __future__ import unicode_literals

import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')

pytestmark = pytest.mark.skipif(
    os.environ.get('MEDUSA_DOCKER_TESTS') != '1' or not shutil.which('docker'),
    reason='Docker entrypoint tests need Docker and MEDUSA_DOCKER_TESTS=1',
)

# Prepare the container's folders, run the entrypoint in a child shell (it ends by exec'ing
# Medusa, which is replaced by a stub start.py), then print uid of every probed path.
SCENARIO = r"""
set -e
mkdir -p /app/medusa/sub /config /tv /movies /downloads
touch /app/medusa/sub/vendored.py /config/config.ini /tv/show.mkv
chown 1000:1000 /app && chown 0:0 /app/medusa/sub/vendored.py
chown -R 0:0 /config /tv /movies
chown 2000:2000 /downloads
printf 'import os\nprint("medusa uid", os.getuid())\n' > /app/medusa/start.py
cd /app/medusa
(PUID=1000 PGID=1000 sh /init.docker) > /tmp/entrypoint.log 2>&1
cat /tmp/entrypoint.log
for path in /app /app/medusa/sub/vendored.py /config /config/config.ini /tv /tv/show.mkv /movies /downloads
do
  echo "owner $path $(stat -c %u $path)"
done
[ -e /anime ] && echo "anime created" || true
"""


def _base_image():
    with open(os.path.join(ROOT, 'Dockerfile')) as handle:
        dockerfile = handle.read()
    python = re.search(r'ARG PYTHON_VERSION=(\S+)', dockerfile).group(1)
    alpine = re.search(r'ARG ALPINE_VERSION=(\S+)', dockerfile).group(1)
    return 'python:{0}-alpine{1}'.format(python, alpine)


@pytest.fixture(scope='module')
def run():
    script = os.path.abspath(os.path.join(ROOT, 'runscripts', 'init.docker'))
    result = subprocess.run(
        ['docker', 'run', '--rm', '-v', '{0}:/init.docker:ro'.format(script), _base_image(), 'sh', '-c', SCENARIO],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr
    owners = dict(line.split()[1:] for line in result.stdout.splitlines() if line.startswith('owner '))
    return result.stdout, owners


def test_medusa_runs_as_the_requested_user(run):
    output, _ = run
    assert 'medusa uid 1000' in output


def test_app_and_config_ownership(run):
    """/config is fixed recursively; /app already matches, so nothing below it is touched."""
    _, owners = run
    assert owners['/config'] == owners['/config/config.ini'] == '1000'
    assert owners['/app'] == '1000'
    assert owners['/app/medusa/sub/vendored.py'] == '0'


def test_media_folders(run):
    """Only empty root-owned media folders are claimed; libraries and other owners are kept."""
    output, owners = run
    assert owners['/movies'] == '1000'
    assert owners['/tv'] == owners['/tv/show.mkv'] == '0'
    assert owners['/downloads'] == '2000'
    assert 'anime created' not in output
