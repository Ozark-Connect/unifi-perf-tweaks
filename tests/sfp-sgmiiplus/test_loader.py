#!/usr/bin/env python3
"""Run the actual loader with isolated hardware stubs; no gateway access."""
import fcntl
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO = Path(__file__).resolve().parents[2]
SCRIPT_FILES = {'eth5': '19-sfp-sgmiiplus-eth5.sh', 'eth6': '20-sfp-sgmiiplus.sh'}
BASELINE = '7775899311f8aab3f972f0857afba22cf2752a59'
# main after the merge of the v5 loaders (hold mode)
BASELINE_V5 = '016e39cda59f232bcb339f08a7f038657c07bc0d'
STUB = r'''#!PYTHON
import fcntl, json, os, signal, sys, time
from pathlib import Path
root = Path(os.environ['LOADER_TEST_ROOT'])
name = Path(sys.argv[0]).name
state_path = root / 'state.json'
s = json.loads(state_path.read_text())
def save():
    temporary = state_path.with_name('state.' + str(os.getpid()) + '.tmp')
    temporary.write_text(json.dumps(s))
    os.replace(temporary, state_path)
def event(value):
    with (root / 'events').open('a') as f: f.write(value + '\n')
if name == 'flock':
    try:
        fcntl.flock(int(sys.argv[-1]), fcntl.LOCK_EX | fcntl.LOCK_NB)
        event('locked')
    except BlockingIOError: sys.exit(1)
elif name == 'sleep':
    s['frac'] = s.get('frac', 0) + float(sys.argv[1]); whole = int(s['frac'] + 1e-9)
    s['frac'] -= whole; s['now'] += whole; s['sleeps'] += 1
    save(); (root / 'uptime').write_text(str(s['now']) + '.00 0.00\n')
    if s['scenario'] == 'clock_lost_in_hold' and s['now'] >= 120 and (root / 'clock').exists():
        (root / 'clock').unlink()
    if s['scenario'] == 'remove_flag_during_hold' and s['now'] >= 200:
        for flag in ('hold', 'hold-eth5', 'hold-eth6'): (root / flag).unlink(missing_ok=True)
    if s['now'] >= s['end']:
        os.kill(os.getppid(), signal.SIGTERM)
    time.sleep(float(os.environ.get('LOADER_TEST_SLEEP', '0')))
elif name == 'date':
    print(s['now'] if sys.argv[1] == '+%s' else 'test-time')
elif name == 'lsmod':
    print('qca_ssdk 1 0')
    if s['loaded']: print(os.environ['LOADER_TEST_MODULE'] + ' 1 0')
elif name == 'insmod':
    assert Path(sys.argv[1]).name == os.environ['LOADER_TEST_MODULE'] + '.ko'
    s['insmod_args'].append([Path(sys.argv[1]).name] + sys.argv[2:])
    s['hold_arg'] = 'hold=1' in sys.argv[2:]
    if s['module_api'] == 'load_error' or (s['module_api'] == 'rerun_load_error' and s['loads'] >= 1) or (s['hold_arg'] and s['module_api'] == 'legacy_reject'):
        save(); event('insmod_failed'); sys.exit(22)
    s['loaded'] = True; s['loads'] += 1; s['load_at'] = s['now']; s['load_times'].append(s['now']); save(); event('insmod')
    if s['scenario'] == 'clock_disappears': (root / 'clock').unlink()
elif name == 'rmmod':
    assert sys.argv[1] == os.environ['LOADER_TEST_MODULE']
    s['loaded'] = False; s['remove_times'].append(s['now']); save(); event('rmmod')
elif name == 'ethtool':
    assert sys.argv[1] == '-m' and sys.argv[2] == os.environ['LOADER_TEST_PORT']
    event('ethtool')
    identity = 'aa'
    if s['scenario'] == 'swap_up': identity = 'aa' if s['now'] < 200 else 'bb'
    if s['scenario'] == 'swap_after_outage': identity = 'aa' if s['now'] < 350 else 'bb'
    if s['scenario'] == 'flapping_ids' and s['now'] >= 200:
        identity = 'bb' if (s['now'] // 60) % 2 else 'cc'
    if s['scenario'] in ('fallback_swaps', 'budget_swaps'):
        identity = format(16 + (s['now'] // 300) % 100, '02x')
    if (root / 'cage_swapped').exists(): identity = 'bb'
    if s['scenario'] != 'empty_cage': print('0x0014: ' + ' '.join([identity] * 64))
elif name == 'cat':
    path = sys.argv[1]
    if path.endswith('/clock'): event('clock ' + str(s['now']))
    if path.endswith('/hold'):
        event('hold_read')
        if not Path(path).exists(): sys.exit(1)
        print('Y' if s['hold_arg'] and s['module_api'] != 'inactive_hold' else 'N')
    elif path.endswith('/clock') and s['scenario'] == 'clock_retries' and s['loads'] < 3:
        print('125000000')
    elif path.endswith('/pcs_link'):
        event('pcs_read')
        up = s['scenario'] != 'fallback_swaps'
        if s['scenario'] in ('budget_swaps', 'remove_flag_during_hold', 'rerun_failure'): up = s['now'] - s['load_at'] < 60
        if s['scenario'] in ('swap_after_outage', 'flapping_ids'): up = s['now'] < 200
        print('1' if up else '0')
    else:
        try: sys.stdout.write(Path(path).read_text())
        except OSError: sys.exit(1)
elif name == 'ip':
    if (root / 'ppp_ipv4').exists(): print('5: ppp0    inet 192.0.2.1 peer 192.0.2.254/32 scope global ppp0')
elif name == 'systemctl' and sys.argv[-1].startswith('sfp-sgmiiplus-') and sys.argv[1] == 'show':
    assert sys.argv[1:] == ['show', '-p', 'LoadState', '--value', 'sfp-sgmiiplus-' + os.environ['LOADER_TEST_PORT'] + '.service'], sys.argv
    # 'loaded' while the unit exists, also with only its start job queued
    load_state = (root / 'unit_load_state').read_text().strip() if (root / 'unit_load_state').exists() else 'not-found'
    event('unit_load_state ' + load_state); print(load_state)
elif name == 'systemctl' and sys.argv[-1].startswith('sfp-sgmiiplus-'):
    assert sys.argv[1:] == ['is-active', 'sfp-sgmiiplus-' + os.environ['LOADER_TEST_PORT'] + '.service'], sys.argv
    states = (root / 'unit_states').read_text().split() if (root / 'unit_states').exists() else []
    # one state per call; the last one repeats
    state = states[0] if states else 'inactive'
    if len(states) > 1: (root / 'unit_states').write_text(' '.join(states[1:]))
    event('unit_state ' + state); print(state); sys.exit(0 if state == 'active' else 3)
elif name == 'systemd-run':
    event('systemd-run ' + json.dumps(sys.argv[1:]))
    if (root / 'systemd_run_fails').exists():
        print('Failed to start transient service unit: ' + (root / 'systemd_run_fails').read_text(), file=sys.stderr); sys.exit(1)
elif name == 'nohup':
    event('nohup ' + json.dumps(sys.argv[1:]))
elif name == 'systemctl':
    pending = root / 'boot_activating'
    if pending.exists():
        # udm-boot still runs on the first call; the named flag appears meanwhile
        what = pending.read_text(); pending.unlink(); print('activating')
        if what == 'LOAD': s['loaded'] = True; save()   # another run switched the port
        else: (root / what).touch()
    else: print('active')
else: raise AssertionError(name)
'''
PPPD = r'''#!PYTHON
import os, signal, sys, time
from pathlib import Path
root = Path(sys.argv[1]); drop = sys.argv[2] == 'drop'
def hup(*_):
    with (root / 'events').open('a') as f: f.write('sighup\n')
    if sys.argv[2] == 'swap': (root / 'cage_swapped').touch()
    if drop:
        (root / 'ppp_ipv4').unlink(missing_ok=True)
        (root / 'pppoe').write_text('Id Address Device\n')
    if sys.argv[2] == 'redial':
        port = (root / 'pppoe').read_text().split()[-1]
        (root / 'pppoe').write_text('Id Address Device\n00000002 aa:bb:cc:dd:ee:ff ' + port + '\n')
signal.signal(signal.SIGHUP, hup)
(root / 'pppd.ready').write_text(str(os.getpid()))
while True: time.sleep(0.05)
'''


class World:
    def __init__(self, scenario='normal', end=600, missing_clock=False, missing_flock=False, bad_lock=False, port='eth6', flag='port', module_api='new', source_text=None, carrier='1', pppd=None, systemd=True, bad_budget=False):
        self.temp = tempfile.TemporaryDirectory(prefix='sgmiiplus-loader-')
        self.root = Path(self.temp.name)
        self.port = port
        uniphy = '2' if port == 'eth5' else '1'
        self.module = 'force_uniphy' + uniphy + '_sgmiiplus'
        self.bin = self.root / 'bin'; self.bin.mkdir()
        stub = self.bin / 'stub'
        stub.write_text(STUB.replace('PYTHON', sys.executable, 1)); stub.chmod(0o755)
        for name in ('flock', 'sleep', 'date', 'lsmod', 'insmod', 'rmmod', 'ethtool', 'cat', 'ip', 'systemctl'):
            if name != 'flock' or not missing_flock: (self.bin / name).symlink_to(stub)
        (self.bin / 'nohup').symlink_to(stub)
        if systemd:
            (self.bin / 'systemd-run').symlink_to(stub); (self.root / 'systemd').mkdir()
        for name in ('grep', 'awk', 'tr', 'head', 'mv'):
            (self.bin / name).symlink_to(shutil.which(name))
        self.pppd = None
        for d in ('peers', 'pppd_run', 'proc'): (self.root / d).mkdir()
        (self.root / 'pppoe').write_text('Id Address Device\n')
        if pppd is not None:
            # A PPPoE session on a VLAN of the port, run by a real process that records SIGHUP.
            # pppd = 'drop' (session ends on SIGHUP), 'keep' (session stays up) or
            # 'swap' (session stays up, the SFP in the cage changes during the hangup),
            # 'redial' (the session ends and persist lists a new one at once, IPv4 kept)
            (self.root / 'peers' / 'ppp0').write_text('plugin rp-pppoe.so ' + port + '.7\npersist\n')
            (self.root / 'pppoe').write_text('Id Address Device\n00000001 aa:bb:cc:dd:ee:ff ' + port + '.7\n')
            (self.root / 'ppp_ipv4').touch()
            helper = self.root / 'pppd.py'; helper.write_text(PPPD.replace('PYTHON', sys.executable, 1))
            self.pppd = subprocess.Popen([sys.executable, str(helper), str(self.root), pppd])
            deadline = time.monotonic() + 5
            while not (self.root / 'pppd.ready').exists() and time.monotonic() < deadline: time.sleep(0.01)
            pid = str(self.pppd.pid)
            (self.root / 'proc' / pid).mkdir()
            (self.root / 'proc' / pid / 'comm').write_text('pppd\n')
            (self.root / 'proc' / pid / 'cmdline').write_bytes(b'/usr/sbin/pppd\0call\0ppp0\0')
            (self.root / 'pppd_run' / 'ppp0.pid').write_text(pid + '\n')
        self.state_path = self.root / 'state.json'
        import json
        self.state_path.write_text(json.dumps(dict(now=100, sleeps=0, end=end, loaded=False, loads=0, load_at=0, load_times=[], remove_times=[], insmod_args=[], hold_arg=False, module_api=module_api, scenario=scenario)))
        (self.root / 'uptime').write_text('100.00 0.00\n')
        (self.root / 'events').touch()
        (self.root / (self.module + '.ko')).write_text('arbitrary module bytes; no version marker required\n')
        params = self.root / 'params'; params.mkdir()
        if module_api not in ('legacy_ignore', 'legacy_reject'): (params / 'hold').touch()
        if module_api != 'missing_pcs': (params / 'pcs_link').touch()
        if flag == 'port': (self.root / ('hold-' + port)).touch()
        elif flag == 'global': (self.root / 'hold').touch()
        elif flag == 'other': (self.root / ('hold-eth5' if port == 'eth6' else 'hold-eth6')).touch()
        else: assert flag == 'none'
        if not missing_clock: (self.root / 'clock').write_text('312500000\n')
        net = self.root / 'net'; (net / 'statistics').mkdir(parents=True)
        (net / 'carrier').write_text(carrier + '\n'); (net / 'statistics/rx_packets').write_text('1\n')
        script = source_text if source_text is not None else Path(os.environ.get('LOADER_UNDER_TEST', REPO / 'scripts' / SCRIPT_FILES[port])).read_text()
        replacements = {
            'LOG_FILE="/var/log/${SCRIPT_NAME}.log"': f'LOG_FILE="{self.root}/loader.log"',
            'MODULE_DIR="/data/sfp-sgmiiplus"': f'MODULE_DIR="{self.root}"',
            'CLOCK_PATH="/sys/kernel/debug/clk/uniphy' + uniphy + '_gcc_tx_clk/clk_rate"': f'CLOCK_PATH="{self.root}/clock"',
            'PARAM_DIR="/sys/module/${MODULE_NAME}/parameters"': f'PARAM_DIR="{params}"',
            'STATE_FILE="/run/${MODULE_NAME}.1g-sfp"': f'STATE_FILE="{self.root}/1g-sfp"',
            'LOCK_FILE="/run/${MODULE_NAME}.loader.lock"': f'LOCK_FILE="{self.root if bad_lock else self.root / "lock"}"',
            '/sys/class/net/${IFACE}': str(net), '/proc/uptime': str(self.root / 'uptime'),
            'PPP_PEERS_DIR="/etc/ppp/peers"': f'PPP_PEERS_DIR="{self.root / "peers"}"',
            'PPP_RUN_DIR="/run"': f'PPP_RUN_DIR="{self.root / "pppd_run"}"',
            'PPPOE_PROC="/proc/net/pppoe"': f'PPPOE_PROC="{self.root / "pppoe"}"',
            'PROC_DIR="/proc"': f'PROC_DIR="{self.root / "proc"}"',
            'HUP_STAMP_FILE="/run/${MODULE_NAME}.pppd-hup"': f'HUP_STAMP_FILE="{self.root / "hup-stamp"}"',
            'BUDGET_FILE="/run/${MODULE_NAME}.reruns"': f'BUDGET_FILE="{self.root / ("missing/reruns" if bad_budget else "reruns")}"',
            'SYSTEMD_RUNTIME_DIR="/run/systemd/system"': f'SYSTEMD_RUNTIME_DIR="{self.root / "systemd"}"',
        }
        for old, new in replacements.items():
            if source_text is None and old != '/proc/uptime': assert old in script, old
            script = script.replace(old, new)
        self.script = self.root / 'loader.sh'; self.script.write_text(script); self.script.chmod(0o755)
        self.env = dict(os.environ, LOADER_TEST_ROOT=str(self.root), LOADER_TEST_MODULE=self.module, LOADER_TEST_PORT=port, PATH=str(self.bin))
        self.processes = []
    def start(self, delay='0', args=('--bg',), script=None, cwd=None):
        env = dict(self.env, LOADER_TEST_SLEEP=delay)
        p = subprocess.Popen(['/bin/sh', script or str(self.script), *args], env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.processes.append(p); return p
    def set_state(self, **values):
        import json
        s = self.state(); s.update(values); self.state_path.write_text(json.dumps(s))
    def finish(self, p):
        out, err = p.communicate(timeout=90)
        assert not out and not err, (out, err)
        return p.returncode
    def state(self):
        import json
        return json.loads(self.state_path.read_text())
    def log(self): return (self.root / 'loader.log').read_text()
    def close(self):
        for p in self.processes:
            if p.poll() is None: p.terminate(); p.communicate(timeout=5)
        if self.pppd is not None and self.pppd.poll() is None: self.pppd.kill(); self.pppd.wait(timeout=5)
        self.temp.cleanup()


class LoaderTests(unittest.TestCase):
    PORT = 'eth6'
    OTHER = 'eth5'

    def world(self, **kw):
        w = World(port=self.PORT, **kw); self.addCleanup(w.close); return w
    def test_normal_success_and_hold(self):
        w = self.world(); w.finish(w.start())
        self.assertEqual(w.state()['loads'], 1)
        self.assertIn('held for 45s', w.log())
        self.assertIn('2.5G SerDes link up', w.log())
    def test_pcs_up_sfp_swap_does_not_reload(self):
        w = self.world(scenario='swap_up'); w.finish(w.start())
        self.assertEqual(w.state()['loads'], 1)
        self.assertIn('without reloading', w.log())
    def test_new_sfp_gets_full_link_timeout_after_previous_outage(self):
        # The old SFP has already spent 150s without PCS when the new ID appears.
        # Stop just before 180s after the first new-ID observation (t=351).
        # Even the interval preceding that observation must not count for it.
        w = self.world(scenario='swap_after_outage', end=530); w.finish(w.start())
        self.assertIn('without reloading', w.log())
        self.assertEqual(w.state()['loads'], 1)
        self.assertNotIn('no 2.5G link for 180s', w.log())
    def test_stable_new_sfp_reloads_after_its_full_timeout(self):
        w = self.world(scenario='swap_after_outage', end=590); w.finish(w.start())
        self.assertEqual(w.state()['load_times'][:2], [100, 531])
        self.assertEqual(w.state()['remove_times'][0], 531)
    def test_flapping_sfp_ids_cannot_extend_outage_beyond_360_seconds(self):
        w = self.world(scenario='flapping_ids', end=620); w.finish(w.start())
        # Last PCS1 observation was t=196, so the hard cap is t=556.
        self.assertEqual(w.state()['remove_times'][0], 556)
        self.assertEqual(w.state()['loads'], 2)
        self.assertIn('360s across SFP identities', w.log())
    def test_budget_includes_fallback_sfp_swaps(self):
        w = self.world(scenario='fallback_swaps', end=2200); w.finish(w.start())
        self.assertEqual(w.state()['loads'], 4)  # initial boot + three recovery runs
        self.assertIn('Recovery budget', w.log())
        self.assertGreaterEqual(w.log().count('links at stock 1G'), 4)
        self.assertGreaterEqual((w.root / 'events').read_text().count('locked'), 5)
    def test_budget_survives_loaded_and_stock_watchers(self):
        w = self.world(scenario='budget_swaps', end=2200); w.finish(w.start())
        self.assertEqual(w.state()['loads'], 4)
        self.assertIn('Recovery budget', w.log())
    def test_budget_expires(self):
        w = self.world(scenario='fallback_swaps', end=4300); w.finish(w.start())
        times = w.state()['load_times']
        self.assertGreater(len(times), 4)
        # The fifth load starts exactly when the oldest recovery admission expires,
        # not a fresh full hour after the budget was exhausted.
        self.assertEqual(times[4], times[1] + 3600)
        self.assertLess(times[3], times[4])
        self.assertIn('Recovery budget', w.log())
    def test_clock_retries_preserve_five_attempt_procedure(self):
        w = self.world(scenario='clock_retries'); w.finish(w.start())
        self.assertEqual(w.state()['loads'], 3)
        self.assertIn('attempt 3/5', w.log())
        self.assertIn('2.5G SerDes link up', w.log())
    def test_clock_disappearing_after_load_removes_module(self):
        w = self.world(scenario='clock_disappears'); self.assertEqual(w.finish(w.start()), 1)
        self.assertEqual(w.state()['loads'], 1)
        self.assertFalse(w.state()['loaded'])
    def test_clock_disappearing_during_hold_stops_without_retry(self):
        w = self.world(scenario='clock_lost_in_hold'); self.assertEqual(w.finish(w.start()), 1)
        self.assertEqual(w.state()['loads'], 1)
        self.assertFalse(w.state()['loaded'])
        self.assertIn('unreadable during hold', w.log())
    def test_global_flag_enables_hold_without_a_binary_marker(self):
        w = self.world(flag='global', end=190); w.finish(w.start())
        self.assertEqual(w.state()['loads'], 1)
        self.assertEqual(w.state()['insmod_args'][0][1:], ['hold=1'])
        self.assertIn('2.5G SerDes link up', w.log())
    def test_removed_flag_does_not_change_automatic_recovery_mode(self):
        w = self.world(scenario='remove_flag_during_hold', end=700); w.finish(w.start())
        self.assertGreater(w.state()['loads'], 1)
        for args in w.state()['insmod_args']: self.assertEqual(args[1:], ['hold=1'])
    def test_legacy_module_ignoring_hold_remains_loaded_without_retry(self):
        w = self.world(module_api='legacy_ignore'); self.assertEqual(w.finish(w.start()), 1)
        self.assertEqual(w.state()['loads'], 1)
        self.assertEqual(len(w.state()['insmod_args']), 1)
        self.assertTrue(w.state()['loaded'])
        self.assertEqual(w.state()['remove_times'], [])
        self.assertIn('loaded legacy module remains loaded', w.log())
        self.assertIn('planned reboot', w.log())
    def test_legacy_module_rejecting_hold_is_not_retried(self):
        w = self.world(module_api='legacy_reject'); self.assertEqual(w.finish(w.start()), 1)
        self.assertEqual(w.state()['loads'], 0)
        self.assertEqual(len(w.state()['insmod_args']), 1)
        self.assertIn('not retrying without hold', w.log())
    def test_module_load_error_is_not_retried_without_hold(self):
        w = self.world(module_api='load_error'); self.assertEqual(w.finish(w.start()), 1)
        self.assertEqual(len(w.state()['insmod_args']), 1)
        self.assertFalse(w.state()['loaded'])
    def test_inactive_hold_or_missing_pcs_leaves_module_loaded(self):
        for api in ('inactive_hold', 'missing_pcs'):
            with self.subTest(api=api):
                w = self.world(module_api=api); self.assertEqual(w.finish(w.start()), 1)
                self.assertEqual(w.state()['loads'], 1)
                self.assertTrue(w.state()['loaded'])
                self.assertEqual(w.state()['remove_times'], [])
                self.assertNotIn('pcs_read', (w.root / 'events').read_text())
    def test_hold_rerun_load_failure_never_retries_without_hold(self):
        w = self.world(scenario='rerun_failure', module_api='rerun_load_error')
        self.assertEqual(w.finish(w.start()), 1)
        self.assertEqual(w.state()['loads'], 1)
        self.assertEqual(len(w.state()['insmod_args']), 2)
        self.assertEqual(len(w.state()['remove_times']), 1)
        self.assertFalse(w.state()['loaded'])
        for args in w.state()['insmod_args']: self.assertEqual(args[1:], ['hold=1'])
        self.assertIn('not retrying without hold', w.log())
    def assert_default(self, w):
        self.assertEqual(w.finish(w.start()), 0)
        for args in w.state()['insmod_args']: self.assertEqual(args, [w.module + '.ko'])
        events = (w.root / 'events').read_text()
        for forbidden in ('locked', 'ethtool', 'pcs_read', 'hold_read'):
            self.assertNotIn(forbidden, events)
        self.assertNotIn('watching', w.log())
    def test_default_accepts_legacy_without_flock_or_clock(self):
        w = self.world(flag='none', module_api='legacy_ignore', missing_flock=True, missing_clock=True)
        self.assert_default(w)
        self.assertEqual(w.state()['loads'], 1)
        self.assertIn('cannot verify clock rate', w.log())
    def test_other_port_flag_does_not_enable_hold(self):
        w = self.world(flag='other', module_api='legacy_ignore', missing_flock=True)
        self.assert_default(w)
        self.assertEqual(w.state()['loads'], 1)
    def test_default_path_matches_original_main(self):
        reference = subprocess.run(['git', 'show', BASELINE + ':scripts/' + SCRIPT_FILES[self.PORT]], cwd=REPO, capture_output=True, text=True)
        if reference.returncode:
            self.fail('original main Git object is missing; fetch baseline ' + BASELINE + ' before running this compatibility test')
        cases = ({}, {'scenario': 'clock_retries'}, {'missing_clock': True}, {'carrier': '0'})
        for options in cases:
            with self.subTest(options=options):
                current = self.world(flag='none', module_api='legacy_ignore', missing_flock=True, **options)
                original = self.world(flag='none', module_api='legacy_ignore', missing_flock=True, source_text=reference.stdout, **options)
                self.assert_default(current); self.assert_default(original)
                self.assertEqual(current.state(), original.state())
                self.assertEqual((current.root / 'events').read_text(), (original.root / 'events').read_text())
                # Logs differ only in the temporary root used by each isolated world.
                self.assertEqual(current.log().replace(str(current.root), '<root>'), original.log().replace(str(original.root), '<root>'))
    def test_empty_cage_never_loads(self):
        w = self.world(scenario='empty_cage', end=300); w.finish(w.start())
        self.assertEqual(w.state()['loads'], 0)
    def test_missing_clock_does_not_load(self):
        w = self.world(missing_clock=True); self.assertEqual(w.finish(w.start()), 1)
        self.assertEqual(w.state()['loads'], 0)
    def test_missing_flock_does_not_load(self):
        w = self.world(missing_flock=True); self.assertEqual(w.finish(w.start()), 1)
        self.assertEqual(w.state()['loads'], 0)
    def test_unwritable_lock_does_not_load(self):
        w = self.world(bad_lock=True); self.assertNotEqual(w.finish(w.start()), 0)
        self.assertEqual(w.state()['loads'], 0)
    def test_real_lock_blocks_second_instance(self):
        w = self.world(end=10000)
        first = w.start(delay='0.03')
        deadline = time.monotonic() + 5
        while not (w.root / 'events').read_text() and time.monotonic() < deadline: time.sleep(0.01)
        self.assertIn('locked', (w.root / 'events').read_text())
        second = w.start()
        self.assertEqual(w.finish(second), 0)
        self.assertIn('Another run is active', w.log())
        self.assertIsNone(first.poll())

    # ─── pppd hangup (on for a PPPoE WAN on the port, off with no-pppd-hup) ───
    def events(self, w): return (w.root / 'events').read_text().split()
    def test_pppd_hup_hangs_up_once_before_the_first_load(self):
        w = self.world(flag='none', pppd='drop')
        self.assertEqual(w.finish(w.start()), 0)
        events = self.events(w)
        self.assertEqual(events.count('sighup'), 1)
        self.assertLess(events.index('sighup'), events.index('insmod'))
        self.assertIn('locked', events)
        self.assertIn('PPPoE session ended after', w.log())
        for args in w.state()['insmod_args']: self.assertEqual(args, [w.module + '.ko'])
    def test_pppd_hup_redial_counts_as_ended(self):
        # Real pppd with persist redials at once: waiting for "no session" never ends
        w = self.world(flag='none', pppd='redial')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertEqual(self.events(w).count('sighup'), 1)
        self.assertIn('PPPoE session ended after', w.log())
        self.assertNotIn('still up', w.log())
        self.assertEqual(w.state()['loads'], 1)
    def test_pppd_hup_once_per_run_across_clock_retries(self):
        w = self.world(flag='none', scenario='clock_retries', pppd='keep')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertEqual(w.state()['loads'], 3)
        self.assertEqual(self.events(w).count('sighup'), 1)
        self.assertIn('still up 10s after SIGHUP', w.log())
    def test_pppd_hup_at_most_once_per_hour_across_hold_recovery(self):
        w = self.world(scenario='budget_swaps', end=2200, pppd='keep')
        w.finish(w.start())
        self.assertGreater(w.state()['loads'], 1)
        self.assertEqual(self.events(w).count('sighup'), 1)
        self.assertIn('at most one per 3600s', w.log())
    def test_pppd_hup_off_flag_or_no_persist_leaves_pppd_alone(self):
        for flag in ('no-pppd-hup', 'no-pppd-hup-' + self.PORT):
            with self.subTest(flag=flag):
                w = self.world(flag='none', pppd='drop'); (w.root / flag).touch()
                self.assertEqual(w.finish(w.start()), 0)
                self.assertNotIn('sighup', self.events(w))
                self.assertNotIn('locked', self.events(w))
                self.assertNotIn('pppd hangup', w.log())
                self.assertEqual(w.state()['loads'], 1)
        w = self.world(flag='none', pppd='drop')
        (w.root / 'peers' / 'ppp0').write_text('plugin rp-pppoe.so ' + self.PORT + '.7\n')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertIn('has no persist', w.log())
    def test_pppd_hup_off_flag_of_the_other_port_is_ignored(self):
        w = self.world(flag='none', pppd='drop'); (w.root / ('no-pppd-hup-' + self.OTHER)).touch()
        self.assertEqual(w.finish(w.start()), 0)
        self.assertEqual(self.events(w).count('sighup'), 1)
    def test_pppd_hup_off_flag_set_during_the_boot_wait_is_honoured(self):
        w = self.world(flag='none', pppd='drop')
        (w.root / 'boot_activating').write_text('no-pppd-hup')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertIn('a no-pppd-hup flag is set', w.log())
        self.assertEqual(w.state()['loads'], 1)
    def test_pppoe_on_the_other_port_changes_nothing(self):
        w = self.world(flag='none', pppd='drop')
        (w.root / 'peers' / 'ppp0').write_text('plugin rp-pppoe.so ' + self.OTHER + '.7\npersist\n')
        (w.root / 'pppoe').write_text('Id Address Device\n00000001 aa:bb:cc:dd:ee:ff ' + self.OTHER + '.7\n')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertNotIn('locked', self.events(w))
        self.assertNotIn('pppd', w.log())
        self.assertEqual(w.state()['loads'], 1)
    def test_pppoe_on_a_port_that_only_shares_the_name_prefix_changes_nothing(self):
        w = self.world(flag='none', pppd='drop')
        (w.root / 'peers' / 'ppp0').write_text('plugin rp-pppoe.so ' + self.PORT + '0.7\npersist\n')
        (w.root / 'pppoe').write_text('Id Address Device\n00000001 aa:bb:cc:dd:ee:ff ' + self.PORT + '0.7\n')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertNotIn('locked', self.events(w))
        self.assertNotIn('pppd', w.log())
        # A session on the look-alike port does not count for a peer on this port either
        w = self.world(flag='none', pppd='drop')
        (w.root / 'pppoe').write_text('Id Address Device\n00000001 aa:bb:cc:dd:ee:ff ' + self.PORT + '0.7\n')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertIn('no PPPoE session with IPv4', w.log())
    def test_pppd_hup_skipped_when_another_run_switched_during_the_boot_wait(self):
        w = self.world(flag='none', pppd='drop')
        (w.root / 'boot_activating').write_text('LOAD')
        w.finish(w.start())
        self.assertNotIn('sighup', self.events(w))
        self.assertIn('was loaded meanwhile', w.log())
        self.assertFalse((w.root / 'hup-stamp').exists())
    def test_pppd_hup_off_flag_works_in_hold(self):
        w = self.world(pppd='drop'); (w.root / 'no-pppd-hup').touch()
        w.finish(w.start())
        self.assertNotIn('sighup', self.events(w))
        self.assertNotIn('pppd hangup', w.log())
        self.assertGreaterEqual(w.state()['loads'], 1)
    def test_pppd_hup_unwritable_lock_switches_without_hangup(self):
        w = self.world(flag='none', bad_lock=True, pppd='drop')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertIn('pppd hangup off:', w.log()); self.assertIn('not writable', w.log())
        self.assertEqual(w.state()['loads'], 1)
    def test_pppd_hup_skip_reason_is_logged_once_per_run(self):
        w = self.world(flag='none', scenario='clock_retries', pppd='drop')
        (w.root / 'pppoe').write_text('Id Address Device\n'); (w.root / 'ppp_ipv4').unlink()
        self.assertEqual(w.finish(w.start()), 0)
        self.assertEqual(w.state()['loads'], 3)
        self.assertEqual(w.log().count('pppd hangup skipped'), 1)
    def test_hold_without_pppoe_reads_the_sfp_as_often_as_before(self):
        reference = subprocess.run(['git', 'show', BASELINE_V5 + ':scripts/' + SCRIPT_FILES[self.PORT]], cwd=REPO, capture_output=True, text=True)
        if reference.returncode: self.fail('main Git object ' + BASELINE_V5 + ' is missing')
        current = self.world(end=400); original = self.world(end=400, source_text=reference.stdout)
        current.finish(current.start()); original.finish(original.start())
        self.assertEqual((current.root / 'events').read_text(), (original.root / 'events').read_text())
        self.assertEqual(current.log().replace(str(current.root), '<root>'), original.log().replace(str(original.root), '<root>'))
    def test_pppd_hup_two_peers_on_the_port_leave_pppd_alone(self):
        w = self.world(flag='none', pppd='drop')
        (w.root / 'peers' / 'ppp1').write_text('plugin rp-pppoe.so ' + self.PORT + '\npersist\n')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertNotIn('locked', self.events(w))
        self.assertIn('2 pppd peers run PPPoE on ' + self.PORT, w.log())
    def test_pppd_hup_session_not_up_switches_without_hangup(self):
        w = self.world(flag='none', pppd='drop')
        (w.root / 'pppoe').write_text('Id Address Device\n'); (w.root / 'ppp_ipv4').unlink()
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertNotIn('locked', self.events(w))
        self.assertIn('no PPPoE session with IPv4', w.log())
        self.assertEqual(w.state()['loads'], 1)
    def test_pppd_hup_skipped_while_another_run_holds_the_lock(self):
        import fcntl
        w = self.world(flag='none', pppd='drop')
        with open(w.root / 'lock', 'a') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertIn('pppd hangup skipped: another run is active', w.log())
        self.assertEqual(w.state()['loads'], 1)
    def test_pppd_hup_without_flock_switches_without_hangup(self):
        w = self.world(flag='none', missing_flock=True, pppd='drop')
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertIn('pppd hangup off: flock is required', w.log())
        self.assertEqual(w.state()['loads'], 1)

    def test_pppd_hup_rechecks_the_sfp_before_loading_in_hold(self):
        w = self.world(end=400, pppd='swap')
        w.finish(w.start())
        events = self.events(w)
        self.assertEqual(events.count('sighup'), 1)
        self.assertIn('removed or replaced; starting over', w.log())
        # No load before the start over; the rerun loads the new SFP without a second hangup
        self.assertGreater(events.index('insmod'), events.index('sighup'))
        self.assertEqual(w.state()['loads'], 1)
        self.assertIn('at most one per 3600s', w.log())
    def test_pppd_hup_skipped_when_the_time_stamp_cannot_be_written(self):
        w = self.world(flag='none', pppd='drop')
        (w.root / 'hup-stamp').mkdir()
        self.assertEqual(w.finish(w.start()), 0)
        self.assertNotIn('sighup', self.events(w))
        self.assertIn('cannot write', w.log())
        self.assertEqual(w.state()['loads'], 1)


    # ─── own systemd unit, adoption of a loaded hold module, budget file ───
    def unit(self): return 'sfp-sgmiiplus-' + self.PORT
    def spawn_events(self, w, nohup=False, **kw):
        self.assertEqual(w.finish(w.start(args=(), **kw)), 0)
        # nohup runs in the background and may record its call after the loader has exited
        deadline = time.monotonic() + 5
        while nohup and 'nohup' not in (w.root / 'events').read_text() and time.monotonic() < deadline: time.sleep(0.01)
        return (w.root / 'events').read_text().splitlines()
    def test_spawn_uses_a_transient_unit(self):
        import json
        for flag in ('none', 'port'):
            with self.subTest(flag=flag):
                w = self.world(flag=flag); events = self.spawn_events(w)
                self.assertEqual(events[0], 'unit_state inactive')
                args = json.loads(events[1].split(' ', 1)[1])
                self.assertEqual(len(events), 2)
                self.assertIn('--unit=' + self.unit(), args); self.assertIn('--collect', args); self.assertIn('--no-block', args)
                self.assertEqual(args[-2:], [str(w.script), '--bg'])
                self.assertFalse((w.root / 'loader.log').exists())
                self.assertEqual(w.state()['sleeps'], 0)
    def test_spawn_passes_an_absolute_path(self):
        import json
        for script, cwd in (('loader.sh', 'root'), ('./loader.sh', 'root'), ('../loader.sh', 'bin')):
            with self.subTest(script=script):
                w = self.world(); events = self.spawn_events(w, script=script, cwd=str(w.root if cwd == 'root' else w.bin))
                path = json.loads(events[1].split(' ', 1)[1])[-2]
                self.assertTrue(path.startswith('/')); self.assertEqual(os.path.realpath(path), os.path.realpath(w.script))
    def test_spawn_does_nothing_while_the_unit_runs(self):
        for state in ('active', 'activating'):
            with self.subTest(state=state):
                w = self.world(); (w.root / 'unit_states').write_text(state)
                self.assertEqual(self.spawn_events(w), ['unit_state ' + state])
                self.assertIn(self.unit() + '.service is already running', w.log())
    def test_spawn_without_systemd_uses_nohup(self):
        import json
        w = self.world(systemd=False); events = self.spawn_events(w, nohup=True)
        self.assertEqual(events, ['nohup ' + json.dumps([str(w.script), '--bg'])])
        w = self.world(); (w.root / 'systemd').rmdir(); events = self.spawn_events(w, nohup=True)
        self.assertEqual(events, ['nohup ' + json.dumps([str(w.script), '--bg'])])
    def test_spawn_falls_back_to_nohup_when_systemd_run_fails(self):
        w = self.world(); (w.root / 'systemd_run_fails').write_text('Access denied')
        events = self.spawn_events(w, nohup=True)
        self.assertEqual([e.split()[0] for e in events], ['unit_state', 'systemd-run', 'unit_load_state', 'nohup'])
        self.assertIn('WARNING: systemd-run failed (Failed to start transient service unit: Access denied)', w.log())
    def test_spawn_does_not_fall_back_when_the_unit_exists(self):
        # Another start won the race: its unit is running, or still inactive with
        # the start job queued; systemd-run fails on the name either way
        for state in ('active', 'inactive'):
            with self.subTest(state=state):
                w = self.world(); (w.root / 'systemd_run_fails').write_text('Unit sfp-sgmiiplus.service was already loaded or has a fragment file.')
                (w.root / 'unit_states').write_text('inactive ' + state); (w.root / 'unit_load_state').write_text('loaded')
                events = self.spawn_events(w)
                time.sleep(0.3)  # a wrong nohup fallback would record its call in the background
                events = (w.root / 'events').read_text().splitlines()
                self.assertEqual([e.split()[0] for e in events], ['unit_state', 'systemd-run', 'unit_load_state'])
                self.assertIn(self.unit() + '.service exists already. Nothing to do.', w.log())
    def killed_watcher(self, end=400, **kw):
        # The first run loads with hold and is killed while watching, as udm-boot's control group kill does
        w = self.world(end=end, **kw); self.assertEqual(w.finish(w.start()), -signal.SIGTERM)
        self.assertTrue(w.state()['loaded']); self.assertIn('Done; watching', w.log())
        return w
    def test_loaded_hold_module_is_watched_again(self):
        for remove_flag in (False, True):
            with self.subTest(remove_flag=remove_flag):
                w = self.killed_watcher(scenario='budget_swaps')
                if remove_flag: (w.root / ('hold-' + self.PORT)).unlink()
                w.set_state(end=1000); w.finish(w.start())
                self.assertIn('already loaded with hold; watching ' + self.PORT + ' again', w.log())
                self.assertNotIn('Nothing to do', w.log())
                # The link was lost at t=160; the adopted watcher recovers with hold=1
                self.assertIn('no 2.5G link for 180s', w.log())
                self.assertGreaterEqual(w.state()['loads'], 2)
                for args in w.state()['insmod_args']: self.assertEqual(args[1:], ['hold=1'])
                self.assertGreaterEqual((w.root / 'events').read_text().split().count('locked'), 2)
    def test_adoption_keeps_a_working_link_loaded(self):
        w = self.killed_watcher(); w.set_state(end=1500); w.finish(w.start())
        self.assertIn('watching ' + self.PORT + ' again', w.log())
        self.assertEqual(w.state()['loads'], 1); self.assertEqual(w.state()['remove_times'], [])
    def test_adoption_respects_a_running_watcher(self):
        w = self.world(end=10000); first = w.start(delay='0.03')
        deadline = time.monotonic() + 30
        while 'Done; watching' not in ((w.root / 'loader.log').read_text() if (w.root / 'loader.log').exists() else '') and time.monotonic() < deadline: time.sleep(0.05)
        self.assertIn('Done; watching', w.log()); self.assertIsNone(first.poll())
        (w.root / ('hold-' + self.PORT)).unlink()
        self.assertEqual(w.finish(w.start()), 0)
        self.assertIn('Another run is active', w.log()); self.assertNotIn('watching ' + self.PORT + ' again', w.log())
        self.assertIsNone(first.poll())
    def test_loaded_module_without_hold_is_left_alone(self):
        for flag, api in (('none', 'new'), ('port', 'new'), ('port', 'legacy_ignore'), ('port', 'missing_pcs')):
            with self.subTest(flag=flag, api=api):
                w = self.world(flag=flag, module_api=api); w.set_state(loaded=True, hold_arg=api == 'missing_pcs')
                self.assertEqual(w.finish(w.start()), 0)
                self.assertTrue(w.log().endswith('already loaded. Nothing to do.\n'))
                self.assertEqual(w.log().count('\n'), 1)
                events = (w.root / 'events').read_text()
                self.assertNotIn('ethtool', events); self.assertNotIn('pcs_read', events)
                self.assertEqual(w.state()['sleeps'], 0)
    def test_budget_survives_a_new_loader_process(self):
        # Uninterrupted, budget_swaps admits recoveries until the budget is used up (see
        # test_budget_survives_loaded_and_stock_watchers). Kill the loader after the
        # second one; the adopting run must not start with a fresh budget.
        w = self.world(scenario='budget_swaps', end=10000); p = w.start(delay='0.002')
        deadline = time.monotonic() + 120
        while w.state()['loads'] < 3 and time.monotonic() < deadline: time.sleep(0.01)
        p.terminate(); p.communicate(timeout=5)
        time.sleep(0.5)  # a stub the shell was running may still save its state
        before = (w.root / 'reruns').read_text().split(); self.assertEqual(len(before), 2)
        s = w.state(); w.set_state(end=s['now'] + 1500)
        w.finish(w.start())
        self.assertIn('Recovery budget (3/h) used up', w.log())
        self.assertEqual(w.state()['loads'] - s['loads'] + (0 if s['loaded'] else -1), 1)
    def test_budget_is_seeded_from_old_rerun_arguments(self):
        # A watcher of the previous version execs the new file with its times as argument
        w = self.world(scenario='fallback_swaps', end=700)
        self.assertEqual(w.finish(w.start(args=('--rerun', ' 20 60 90', '1'))), -signal.SIGTERM)
        self.assertEqual(w.state()['loads'], 0)
        self.assertIn('Recovery budget (3/h) used up; leaving stock SGMII 1G for 3520s', w.log())
        self.assertEqual((w.root / 'reruns').read_text().split(), ['20', '60', '90'])
    def test_budget_file_is_validated_and_merged_with_arguments(self):
        w = self.world(scenario='fallback_swaps', end=700)
        # Garbage, times in the future, leading zeros (octal or invalid in $(( ))) and
        # duplicates are dropped; the oldest entry is not the first one
        (w.root / 'reruns').write_text('90 x 99999999999999999999999 5000 060 08 010 *\n-1 90\n')
        self.assertEqual(w.finish(w.start(args=('--rerun', '60 20', '1'))), -signal.SIGTERM)
        self.assertIn('Recovery budget (3/h) used up; leaving stock SGMII 1G for 3520s', w.log())
        self.assertEqual(sorted((w.root / 'reruns').read_text().split(), key=int), ['20', '60', '90'])
    def test_fresh_run_waits_while_the_budget_is_used_up(self):
        # A loader started by hand (or a new unit) with the module unloaded is not
        # counted, but it must not load while earlier recoveries used up the budget
        w = self.world(end=700); (w.root / 'reruns').write_text('20 60 90\n')
        self.assertEqual(w.finish(w.start()), -signal.SIGTERM)
        self.assertEqual(w.state()['loads'], 0)
        self.assertIn('Recovery budget (3/h) used up; leaving stock SGMII 1G for 3520s', w.log())
    def test_fresh_run_within_the_budget_is_not_counted(self):
        w = self.world(end=400); (w.root / 'reruns').write_text('20 60\n')
        w.finish(w.start())
        self.assertEqual(w.state()['loads'], 1); self.assertIn('2.5G SerDes link up', w.log())
        self.assertEqual((w.root / 'reruns').read_text().split(), ['20', '60'])
    def test_unwritable_budget_file_keeps_the_budget_in_the_arguments(self):
        w = self.world(scenario='fallback_swaps', end=2200, bad_budget=True); w.finish(w.start())
        self.assertEqual(w.state()['loads'], 4)
        self.assertIn('Recovery budget', w.log()); self.assertIn('WARNING: cannot write', w.log())


class Eth5LoaderTests(LoaderTests):
    PORT = 'eth5'
    OTHER = 'eth6'


if __name__ == '__main__': unittest.main()
