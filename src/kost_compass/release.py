"""Put the checked offers online: write the files, build the app, deploy it, and look at the result."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from .publish import publish
from .refresh import ROOT

APP = ROOT / 'app'
SITE_URL = 'https://kost-compass.vercel.app'
LEAST_KEPT = 0.7  # a list this much shorter than the one online needs a person to look first


def run(command: Sequence[str], folder: Path) -> None:
    found = shutil.which(command[0])
    if found is None:
        raise OSError(f'{command[0]} is not installed')
    done = subprocess.run([found, *command[1:]], cwd=folder, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
    if done.returncode:
        raise OSError(f'{command[0]} {command[1]} failed:\n' + '\n'.join((done.stdout + done.stderr).splitlines()[-20:]))


def online(url: str = SITE_URL) -> dict[str, Any]:
    with urlopen(Request(f'{url}/listings.json', headers={'Cache-Control': 'no-cache'}), timeout=60) as answer:
        return json.load(answer)


def release(conn: Any, *, app: Path = APP, execute: Callable[[Sequence[str], Path], None] = run,
            live: Callable[[], dict[str, Any]] = online) -> dict[str, Any]:
    """Stops before the deploy when the new list lost too many kosts, and fails when the site does not show it afterwards."""
    if not os.environ.get('VERCEL_TOKEN'):
        raise OSError('VERCEL_TOKEN is not set')
    before = len(live()['buildings'])
    target = app / 'public/listings.json'
    counts = publish(conn, target)
    if counts['buildings'] < LEAST_KEPT * before:
        raise ValueError(f"only {counts['buildings']} kosts, {before} are online; not deployed")
    execute(('pnpm', 'install', '--frozen-lockfile'), app)
    execute(('pnpm', 'build'), app)
    execute(('pnpm', 'pack-site'), app)
    execute(('vercel', 'deploy', '--prod', '--yes'), app / 'site')  # reads VERCEL_TOKEN, VERCEL_ORG_ID and VERCEL_PROJECT_ID
    if live() != json.loads(target.read_text(encoding='utf-8')):
        raise ValueError('the site does not show the new list')
    return counts | {'before': before}
