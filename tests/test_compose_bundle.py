import json
import os
import runpy
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
package = runpy.run_path(str(ROOT / 'scripts/package_compose.py'))['package']


@pytest.mark.skipif(not (ROOT / '.git').exists(), reason='release packaging uses the git index')
def test_compose_bundle_is_self_contained(tmp_path):
    out = tmp_path / 'package.zip'
    package(ROOT, out)
    with zipfile.ZipFile(out) as archive:
        assert archive.testzip() is None
        folder = 'MediaLink-Compose/'
        names = {item.removeprefix(folder) for item in archive.namelist()}
        assert {'start.sh', 'start.command', 'start.cmd', 'README.md', 'docs/DOCKER.md',
                'docker-compose.yml', 'docker-compose.existing.yml', 'docker-compose.build.yml', 'Dockerfile', '.dockerignore',
                'backend/medialink/app.py', 'backend/medialink/deployment.py', 'frontend/src/main.ts',
                'frontend/src/assets/tmdb-logo.svg', 'frontend/package-lock.json', 'uv.lock'} <= names
        assert {n for n in names if n.startswith('.env')} == {'.env.example', '.env.existing.example'}
        assert not any(n.startswith(('tests/', 'deploy/', '.git/', 'frontend/dist/', 'frontend/node_modules/'))
                       or n.endswith(('.db', '.key', '.strm', '.log', '.plist', '.enc')) for n in names)
        assert archive.getinfo(folder + 'start.command').external_attr >> 16 & 0o111
        readme = archive.read(folder + 'README.md')
        assert b'](docs/DOCKER.md)' in readme and b'](../docs/' not in readme
        for name in ('pyproject.toml', 'uv.lock'):
            stamp = time.localtime((ROOT / name).stat().st_mtime)
            assert archive.getinfo(folder + name).date_time == (*stamp[:5], stamp.tm_sec // 2 * 2)
        assert b'\r' not in archive.read(folder + 'start.sh')
        assert b'\r\n' in archive.read(folder + 'start.cmd')


@pytest.mark.skipif(not shutil.which('docker'), reason='requires Docker Compose CLI')
def test_compose_profiles(tmp_path):
    # Parse only. Do not start an engine, load the developer's .env, or create services.
    env = {'PATH': os.environ['PATH']}
    if subprocess.run(['docker', 'compose', 'version'], env=env, capture_output=True).returncode:
        pytest.skip('requires Docker Compose CLI')
    for filename in ('docker-compose.yml', 'docker-compose.existing.yml', 'docker-compose.build.yml',
                     '.env.example', '.env.existing.example'):
        shutil.copy(ROOT / filename, tmp_path / filename)

    def config(suffix='', build=False, **settings):
        command = ['docker', 'compose', '-p', 'sample', '--env-file', f'.env{suffix}.example',
                   '-f', f'docker-compose{suffix}.yml']
        if build:
            command += ['-f', 'docker-compose.build.yml']
        result = subprocess.run([*command, 'config', '--format', 'json'], cwd=tmp_path,
                                env={**env, **settings}, capture_output=True, check=True)
        return json.loads(result.stdout)['services']

    full = config()
    single = config('.existing')
    assert set(full) == {'openlist-init', 'openlist', 'emby', 'medialink'} and set(single) == {'medialink'}
    assert all('build' not in service for service in [*full.values(), single['medialink']])
    init = full['openlist-init']
    assert init['image'] == full['openlist']['image'] and init['image'].startswith('openlistteam/openlist:')
    assert init['network_mode'] == 'none' and init['read_only'] and init['cap_add'] == ['CHOWN']
    assert full['openlist']['user'] == '1001:1001'
    assert full['openlist']['depends_on']['openlist-init']['condition'] == 'service_completed_successfully'
    assert {v['target'] for v in init['volumes']} == {'/opt/openlist/data', '/opt/openlist/strm'}
    assert 'chown -R' not in str(init['command'])
    for suffix in ('', '.existing'):
        pinned = config(suffix, MEDIALINK_IMAGE='viol1n/medialink:sha-eff60c7')
        assert pinned['medialink']['image'] == 'viol1n/medialink:sha-eff60c7'
        local = config(suffix, build=True)['medialink']
        assert local['image'] == 'sample:local' and local['pull_policy'] == 'build'
        assert local['build']['target'] == 'medialink'
    assert not full['emby'].get('init')  # s6 must be PID 1
    assert next(v for v in full['emby']['volumes'] if v['target'] == '/mnt/strm')['read_only']
    for service in [full['medialink'], full['openlist'], full['emby'], single['medialink']]:
        assert all(p['host_ip'] == '127.0.0.1' for p in service['ports'])
    for ml in [full['medialink'], single['medialink']]:
        assert ml['image'] == 'viol1n/medialink:latest'
        assert ml['environment']['MEDIALINK_SETUP_MODE'] == 'cli'
        mounts = {v['target']: v for v in ml['volumes']}
        assert mounts['/openlist-data']['read_only'] and not mounts['/strm'].get('read_only')
    for key in ['OPENLIST_URL', 'EMBY_URL', 'OPENLIST_DATA_DIR', 'STRM_DIR']:
        with pytest.raises(subprocess.CalledProcessError):
            config('.existing', **{key: ''})
