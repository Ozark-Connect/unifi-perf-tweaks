#!/usr/bin/env python3
"""Run scripts/25-pppoe-gro.sh with isolated stubs; no gateway access.

Stage A: the foreground part (spawn through systemd-run or the nohup fallback).
Stage B: the --bg part (load, marker hold in the main process, signals, lock).
"""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = Path(os.environ.get('LOADER_UNDER_TEST', REPO / 'scripts' / '25-pppoe-gro.sh'))
SHELL = shutil.which('dash') or shutil.which('sh')
UNAME_R = '5.4.213-ui-ipq9574'
UNAME_V = '#5.4.213 SMP PREEMPT Test build'
HASH_CONFIG, HASH_PPPOE, HASH_NSS, HASH_MODULE = ('%064x' % n for n in (1, 2, 3, 4))
SPAWN_ARGV = ['--unit=pppoe-gro', '--collect', '--quiet', '--no-block',
              '--description=PPPoE GRO module loader', '/bin/sh']

STUB = r'''#!PYTHON
import json, os, sys, time
from pathlib import Path
root = Path(os.environ['LOADER_TEST_ROOT'])
name = Path(sys.argv[0]).name
def event(value):
    with (root / 'events').open('a') as f: f.write(value + '\n')
def flag(n): return (root / n).exists()
def text(n, default=''): return (root / n).read_text().strip() if flag(n) else default
if name == 'systemctl':
    if sys.argv[1] == 'is-active':
        state = text('active_state', 'inactive'); event('is-active ' + state); print(state)
        sys.exit(0 if state == 'active' else 3)
    assert sys.argv[1:4] == ['show', '-p', 'LoadState'], sys.argv
    state = text('load_state', 'not-found'); event('load-state ' + state); print(state)
elif name == 'systemd-run':
    event('systemd-run ' + json.dumps(sys.argv[1:]))
    if flag('systemd_run_fails_once'):
        (root / 'systemd_run_fails_once').unlink()
        print('Failed to start transient service unit: exists', file=sys.stderr); sys.exit(1)
    if flag('systemd_run_fails'):
        print('Failed to start transient service unit: test', file=sys.stderr); sys.exit(1)
elif name == 'nohup':
    event('nohup ' + json.dumps(sys.argv[1:]))
elif name == 'uname':
    print(os.environ['LOADER_TEST_UNAME_' + sys.argv[1][1:].upper()])
elif name == 'zcat':
    print('kernel config')
elif name == 'sha256sum':
    if len(sys.argv) == 1:
        sys.stdin.read(); print(os.environ['LOADER_TEST_HASH_CONFIG'] + '  -')
    else:
        p = sys.argv[1]
        h = os.environ['LOADER_TEST_HASH_PPPOE'] if p.endswith('/pppoe.ko') else \
            os.environ['LOADER_TEST_HASH_NSS'] if p.endswith('/qca-nss-dp.ko') else os.environ['LOADER_TEST_HASH_MODULE']
        if not Path(p).exists(): sys.exit(1)
        print(h + '  ' + p)
elif name == 'sync':
    pass
elif name == 'lsmod':
    print('Module Size Used by')
    if flag('vendor_pppoe'): print('pppoe 1 0')
    if flag('loaded'): print('pppoe_gro 1 0')
elif name == 'insmod':
    event('insmod-start')
    if flag('insmod_sleep'): time.sleep(float(text('insmod_sleep')))
    if flag('insmod_fails'): event('insmod-failed'); sys.exit(1)
    (root / 'loaded').touch()
    d = root / 'sysmodule' / 'pppoe_gro'; d.mkdir(parents=True, exist_ok=True)
    (d / 'initstate').write_text('live\n')
    event('insmod')
elif name == 'rmmod':
    event('rmmod'); (root / 'loaded').unlink(missing_ok=True)
else:
    raise AssertionError(name)
'''
REAL_TOOLS = ('mkdir', 'readlink', 'date', 'tr', 'cat', 'head', 'cut', 'grep', 'awk',
              'rm', 'sleep', 'flock', 'dirname')
STUBBED = ('systemctl', 'systemd-run', 'nohup', 'uname', 'zcat', 'sha256sum', 'sync',
           'lsmod', 'insmod', 'rmmod')


def wait_for(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


class World:
    def __init__(self, hold=3, systemd=True, systemd_run=True, uptime=None):
        self.temp = tempfile.TemporaryDirectory(prefix='pppoe-gro-loader-')
        self.root = Path(self.temp.name)
        self.hold = hold
        self.procs = []
        self.bin = self.root / 'bin'; self.bin.mkdir()
        stub = self.bin / 'stub'
        stub.write_text(STUB.replace('PYTHON', sys.executable, 1)); stub.chmod(0o755)
        for name in STUBBED:
            if name != 'systemd-run' or systemd_run:
                (self.bin / name).symlink_to(stub)
        for name in REAL_TOOLS:
            (self.bin / name).symlink_to(shutil.which(name))
        self.base = self.root / 'base'
        self.log = self.root / 'loader.log'
        self.lock = self.root / 'lock'
        self.marker = self.base / 'loading.marker'
        self.events = self.root / 'events'; self.events.touch()
        (self.root / 'scripts').mkdir()
        self.script = (self.root / 'scripts' / '25-pppoe-gro.sh').resolve()
        # fixtures for the --bg part
        (self.root / 'vendor_pppoe').touch()
        net = self.root / 'sysnet'
        (net / 'eth6').mkdir(parents=True); (net / 'ppp0').mkdir()
        (net / 'ppp0' / 'operstate').write_text('unknown\n')
        (self.root / 'pppoe').write_text('Id Address Device\n00000001 aa:bb:cc:dd:ee:ff eth6\n')
        self.base.mkdir()
        (self.base / 'pppoe_gro.ko').write_text('module\n')
        for rel in ('kernel/drivers/net/ppp/pppoe.ko', 'extra/qca-nss-dp.ko'):
            p = self.root / 'lib' / UNAME_R / rel
            p.parent.mkdir(parents=True, exist_ok=True); p.write_text('x\n')
        text = SCRIPT.read_text()
        for old, new, count in (
            ('BASE_DIR="/data/pppoe-gro"', f'BASE_DIR="{self.base}"', 1),
            ('LOG_FILE="/var/log/${SCRIPT_NAME}.log"', f'LOG_FILE="{self.log}"', 1),
            ('LOCK_FILE="/run/${SCRIPT_NAME}.lock"', f'LOCK_FILE="{self.lock}"', 1),
            ('SYSTEMD_RUNTIME_DIR="/run/systemd/system"',
             'SYSTEMD_RUNTIME_DIR="%s"' % (self.root / 'systemd' if systemd else self.root / 'no-systemd'), 1),
            ('STABLE_SECS=60 ', 'STABLE_SECS=1 ', 1),
            ('POLL_SECS=5', 'POLL_SECS=1', 1),
            ('MARKER_HOLD_SECS=600', f'MARKER_HOLD_SECS={hold}', 1),
            ('/sys/class/net', str(net), None),
            ('/proc/net/pppoe', str(self.root / 'pppoe'), None),
            ('/proc/config.gz', str(self.root / 'config.gz'), None),
            ('/proc/uptime', uptime or '/proc/uptime', 1),
            ('/sys/module', str(self.root / 'sysmodule'), None),
            ('/lib/modules/', str(self.root / 'lib') + '/', None),
            ('    sleep 2\n', '    sleep 0.2\n', 1),
            ('EXP_MODULE_SHA="2acd7a1b7921364a2460670d06c382a7f6772faf7e7508431f696da454567875"',
             f'EXP_MODULE_SHA="{HASH_MODULE}"\nVERIFIED_BUILDS=\'{UNAME_V}|{HASH_CONFIG}|{HASH_PPPOE}|{HASH_NSS}\'', 1),
        ):
            found = text.count(old)
            assert found == (count or found) and found > 0, (old, found)
            text = text.replace(old, new)
        # the spawn argv keeps its literal /bin/sh: the stubs only record it
        assert text.count('/bin/sh "$self" --bg') == 2
        self.script.write_text(text)
        (self.root / 'systemd').mkdir()

    def set(self, name, value=''):
        (self.root / name).write_text(value)

    def env(self):
        return {'PATH': str(self.bin), 'LOADER_TEST_ROOT': str(self.root),
                'LOADER_TEST_UNAME_R': UNAME_R, 'LOADER_TEST_UNAME_V': UNAME_V,
                'LOADER_TEST_HASH_CONFIG': HASH_CONFIG, 'LOADER_TEST_HASH_PPPOE': HASH_PPPOE,
                'LOADER_TEST_HASH_NSS': HASH_NSS, 'LOADER_TEST_HASH_MODULE': HASH_MODULE}

    def start(self, *args, cwd=None, argv=None):
        proc = subprocess.Popen(argv or [SHELL, str(self.script), *args], env=self.env(),
                                cwd=cwd or self.root, start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(proc)
        return proc

    def run(self, *args, cwd=None, argv=None):
        return self.start(*args, cwd=cwd, argv=argv).wait(timeout=30)

    def event_list(self):
        return self.events.read_text().splitlines()

    def log_text(self):
        return self.log.read_text() if self.log.exists() else ''

    def spawn_events(self):
        return [e for e in self.event_list() if e.startswith(('systemd-run', 'nohup'))]

    def close(self):
        for proc in self.procs:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        self.temp.cleanup()


class Base(unittest.TestCase):
    def world(self, **kwargs):
        w = World(**kwargs)
        self.addCleanup(w.close)
        return w


class SpawnTests(Base):
    def test_systemd_run_used(self):
        w = self.world()
        self.assertEqual(w.run(), 0)
        self.assertEqual(w.event_list(), ['is-active inactive',
                         'systemd-run ' + json.dumps(SPAWN_ARGV + [str(w.script), '--bg'])])

    def test_relative_invocation_passes_absolute_path(self):
        w = self.world()
        self.assertEqual(w.run(argv=[SHELL, '25-pppoe-gro.sh'], cwd=w.script.parent), 0)
        run = [e for e in w.event_list() if e.startswith('systemd-run')]
        self.assertEqual(run, ['systemd-run ' + json.dumps(SPAWN_ARGV + [str(w.script), '--bg'])])

    def test_unit_already_active(self):
        for state in ('active', 'activating', 'reloading', 'refreshing'):
            with self.subTest(state=state):
                w = self.world()
                w.set('active_state', state)
                self.assertEqual(w.run(), 0)
                self.assertEqual(w.spawn_events(), [])
                self.assertIn('already running', w.log_text())

    def test_nohup_without_systemd(self):
        for label, kwargs in (('no systemd-run', dict(systemd_run=False)),
                              ('no runtime dir', dict(systemd=False))):
            with self.subTest(label):
                w = self.world(**kwargs)
                self.assertEqual(w.run(), 0)
                self.assertTrue(wait_for(lambda: w.event_list()))  # nohup runs in the background
                self.assertEqual(w.event_list(), ['nohup ' + json.dumps(['/bin/sh', str(w.script), '--bg'])])

    def test_systemd_run_fails_unit_unknown(self):
        w = self.world()
        w.set('systemd_run_fails')
        self.assertEqual(w.run(), 0)
        self.assertIn('WARNING: systemd-run failed', w.log_text())
        self.assertTrue(wait_for(lambda: w.event_list()[-1].startswith('nohup')))  # runs in the background
        self.assertEqual(w.event_list()[-1], 'nohup ' + json.dumps(['/bin/sh', str(w.script), '--bg']))
        self.assertEqual(len([e for e in w.event_list() if e.startswith('nohup')]), 1)

    def test_systemd_run_fails_unit_exists(self):
        for state in ('inactive', 'deactivating'):
            with self.subTest(state=state):
                w = self.world()
                w.set('systemd_run_fails'); w.set('load_state', 'loaded'); w.set('active_state', state)
                self.assertEqual(w.run(), 0)
                self.assertIn('exists already', w.log_text())
                self.assertFalse([e for e in w.event_list() if e.startswith('nohup')])

    def test_systemd_run_retried_once(self):
        # a unit that has just stopped can stay loaded until systemd collects it
        w = self.world()
        w.set('systemd_run_fails_once')
        self.assertEqual(w.run(), 0)
        self.assertEqual(len([e for e in w.event_list() if e.startswith('systemd-run')]), 2)
        self.assertFalse([e for e in w.event_list() if e.startswith(('nohup', 'load-state'))])
        self.assertNotIn('WARNING', w.log_text())

    def test_unresolvable_self(self):
        w = self.world()
        # sourced by `sh -c`, $0 is "no-such-shell": not a file in the cwd
        self.assertEqual(w.run(argv=[SHELL, '-c', f'. "{w.script}"', 'no-such-shell']), 0)
        self.assertIn('ERROR: cannot re-exec', w.log_text())
        self.assertEqual(w.spawn_events(), [])


class LoadTests(Base):
    def holder_pids(self, hold):
        out = subprocess.run(['pgrep', '-f', f'sleep {hold}'], capture_output=True, text=True).stdout
        return out.split()

    def start_loading(self, w, *extra):
        proc = w.start('--bg', *extra)
        return proc

    def wait_log(self, w, text, timeout=10):
        self.assertTrue(wait_for(lambda: text in w.log_text(), timeout), w.log_text())

    def test_normal(self):
        w = self.world(hold=3)
        proc = self.start_loading(w)
        self.assertTrue(wait_for(w.marker.exists))
        self.assertRegex(w.marker.read_text(), r'^\d+ \d+\n$')
        self.wait_log(w, 'loaded OK')
        self.assertIsNone(proc.poll())
        self.assertEqual(proc.wait(timeout=15), 0)
        self.assertFalse(w.marker.exists())
        self.assertIn('considered stable', w.log_text())

    def test_sigterm_during_hold(self):
        w = self.world(hold=37)
        proc = self.start_loading(w)
        self.wait_log(w, 'loaded OK')
        self.assertTrue(w.marker.exists())
        self.assertTrue(wait_for(lambda: self.holder_pids(37)))
        start = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=10), 0)
        self.assertLess(time.monotonic() - start, 5)
        self.assertFalse(w.marker.exists())
        self.assertIn('orderly stop within hold time', w.log_text())
        self.assertTrue(wait_for(lambda: not self.holder_pids(37), 3), 'orphaned hold sleep')

    def test_group_sigterm_during_hold(self):
        # systemd stops the unit with SIGTERM to every process in its cgroup
        w = self.world(hold=43)
        proc = self.start_loading(w)
        self.wait_log(w, 'loaded OK')
        self.assertTrue(wait_for(lambda: self.holder_pids(43)))
        os.killpg(proc.pid, signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=10), 0)
        self.assertFalse(w.marker.exists())
        self.assertIn('orderly stop within hold time', w.log_text())

    def test_hold_without_usable_uptime(self):
        # no monotonic clock: one sleep, then the marker is released as before
        for content in (None, '', 'garbage 1\n'):
            with self.subTest(content=content):
                path = Path(tempfile.mkdtemp()) / 'uptime'
                if content is not None:
                    path.write_text(content)
                w = self.world(hold=2, uptime=str(path))
                proc = self.start_loading(w)
                self.assertEqual(proc.wait(timeout=15), 0)
                self.assertFalse(w.marker.exists())
                self.assertIn('considered stable', w.log_text())

    @unittest.skipUnless(Path('/proc/uptime').exists(), 'needs /proc/uptime')
    def test_hold_sleep_killed_from_outside(self):
        # the marker stays for the whole hold even if its sleep dies early
        w = self.world(hold=5)
        proc = self.start_loading(w)
        self.wait_log(w, 'loaded OK')
        start = time.monotonic()
        self.assertTrue(wait_for(lambda: self.holder_pids(5)))
        for pid in self.holder_pids(5):
            os.kill(int(pid), signal.SIGKILL)
        time.sleep(1)
        self.assertIsNone(proc.poll())
        self.assertTrue(w.marker.exists())
        self.assertEqual(proc.wait(timeout=15), 0)
        self.assertGreater(time.monotonic() - start, 3)
        self.assertFalse(w.marker.exists())
        self.assertIn('considered stable', w.log_text())

    def test_sigkill_during_hold_keeps_marker(self):
        w = self.world(hold=41)
        proc = self.start_loading(w)
        self.wait_log(w, 'loaded OK')
        proc.send_signal(signal.SIGKILL); proc.wait()
        self.assertTrue(w.marker.exists())
        self.assertEqual(w.run('--bg'), 1)
        self.assertIn('ERROR: ' + str(w.marker) + ' present', w.log_text())
        self.assertEqual(w.event_list().count('insmod'), 1)
        self.assertEqual(w.event_list().count('insmod-start'), 1)

    def test_sigterm_during_insmod(self):
        w = self.world(hold=37)
        w.set('insmod_sleep', '1')
        proc = self.start_loading(w)
        self.assertTrue(wait_for(lambda: 'insmod-start' in w.event_list()))
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=15), 0)
        self.assertFalse(w.marker.exists())
        self.assertIn('stopped during the load, module loaded, no boot-loop protection', w.log_text())

    def test_foreign_marker_stays(self):
        w = self.world(hold=3)
        proc = self.start_loading(w)
        self.wait_log(w, 'loaded OK')
        w.marker.write_text('foreign 1\n')
        self.assertEqual(proc.wait(timeout=15), 0)
        self.assertEqual(w.marker.read_text(), 'foreign 1\n')
        self.assertIn('belongs to a newer load', w.log_text())

    def test_lock_free_during_hold_and_held_while_loading(self):
        w = self.world(hold=6)
        w.set('insmod_sleep', '2')
        proc = self.start_loading(w)
        self.assertTrue(wait_for(lambda: 'insmod-start' in w.event_list()))
        self.assertEqual(w.run('--bg'), 0)
        self.assertIn('another instance is running', w.log_text())
        self.assertEqual(w.event_list().count('insmod-start'), 1)
        self.wait_log(w, 'loaded OK')

        def lock_free():
            return subprocess.run(['flock', '-n', str(w.lock), 'true']).returncode == 0
        self.assertTrue(wait_for(lock_free, 3), 'lock still held during the marker hold')
        proc.send_signal(signal.SIGTERM); proc.wait(timeout=10)

    def test_already_loaded(self):
        w = self.world()
        w.set('loaded')
        self.assertEqual(w.run('--bg'), 0)
        self.assertIn('already loaded, nothing to do', w.log_text())
        self.assertFalse([e for e in w.event_list() if e.startswith('insmod')])
        self.assertFalse(w.marker.exists())

    def test_insmod_fails(self):
        w = self.world()
        w.set('insmod_fails')
        self.assertEqual(w.run('--bg'), 1)
        self.assertFalse(w.marker.exists())
        self.assertIn('insmod failed', w.log_text())


if __name__ == '__main__':
    unittest.main()
