#!/usr/bin/env python3
"""Run the real 08 and 09 scripts against a temporary root; no gateway access.

Needs Linux root and a private mount namespace, for real bind mounts:

    wsl -d Ubuntu -u root -- unshare -m --propagation private python3 -I tests/postgresql-ssd/test_offload.py

The eMMC is a directory under /tmp. The SSD is a tmpfs mounted at <root>/volume1, so the two
have different st_dev, as on the gateway. systemctl, psql/runuser, pg_isready, logger and the
model check are stubs; chown and stat map the postgres owner to root; mount, umount, mountpoint, cp, flock and timeout are real.
The scripts' absolute paths (/data, /etc/default/postgresql, /etc/systemd/system, /etc/cron.d,
/run, /volume1) are rewritten into the temporary root.
"""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
OFFLOAD = REPO / 'scripts' / '08-postgresql-ssd-offload.sh'
BACKUP = REPO / 'scripts' / '09-postgresql-ssd-backup.sh'
PATH_PREFIXES = ('/data/', '/etc/default/postgresql', '/etc/systemd/system', '/etc/cron.d',
                 '/run/', '/volume1', '/volume/')

# One stub for every faked command; dispatches on its own name. State lives in <root>/state.json.
STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
root = Path(os.environ['PG_TEST_ROOT'])
name = Path(sys.argv[0]).name
state_path = root / 'state.json'
s = json.loads(state_path.read_text())
args = sys.argv[1:]
def save(): state_path.write_text(json.dumps(s))
def event(text):
    with (root / 'events').open('a') as f: f.write(text + '\n')
def pgdata(unit):
    gen = unit.split('@')[1].split('-')[0]
    return root / 'data' / 'postgresql' / gen / 'apps' / 'data'
if name == 'systemctl':
    quiet = '--quiet' in args
    args = [a for a in args if a != '--quiet']
    verb, unit = args[0], (args[1] if len(args) > 1 else '')
    units = s.setdefault('units', {})
    if verb == 'is-active':
        st = units.get(unit, 'inactive')
        if not quiet: print(st)
        sys.exit(0 if st == 'active' else 3)
    if verb == 'start':
        event('start ' + unit)
        if unit.startswith('postgresql@'):
            if s.get('fail_pg_start'): sys.exit(1)
            (pgdata(unit) / 'postmaster.pid').write_text('1\n')
        units[unit] = 'active'; save(); sys.exit(0)
    if verb == 'stop':
        event('stop ' + unit)
        if unit.startswith('postgresql@'):
            (pgdata(unit) / 'postmaster.pid').unlink(missing_ok=True)
        units[unit] = 'inactive'; save(); sys.exit(0)
    if verb == 'list-dependencies':
        print('unifi.service'); sys.exit(0)
    if verb == 'daemon-reload':
        event('daemon-reload'); sys.exit(0)
    sys.exit(0)
if name == 'runuser':
    query = args[-1]
    unit = 'postgresql@%s-apps.service' % s['gen']
    if s['units'].get(unit) != 'active': sys.exit(2)
    if 'data_directory' in query: print(pgdata(unit))
    elif 'server_version_num' in query: print(s['gen'] + '0025')
    elif 'pg_database' in query: print('\n'.join(s.get('databases', ['unifi-network'])))
    elif 'unifi-network' in query: print('1')
    sys.exit(0)
if name == 'pg_isready':
    sys.exit(0 if s['units'].get('postgresql@%s-apps.service' % s['gen']) == 'active' else 2)
if name == 'ubnt-device-info':
    print('UCGF'); sys.exit(0)
if name == 'logger':
    with (root / 'syslog').open('a') as f: f.write(' '.join(args) + '\n')
    sys.exit(0)
if name == 'findmnt':
    sys.exit(1)
if name == 'sleep':
    sys.exit(0)
if name in ('chown', 'stat'):
    # The test host has no postgres user: map it to root, both ways.
    import subprocess
    real = [a.replace('postgres:postgres', 'root:root') if name == 'chown' else a for a in args]
    r = subprocess.run(['/usr/bin/' + name, *real], capture_output=True, text=True)
    out = r.stdout
    if name == 'stat' and any('%U' in a or '%G' in a for a in args): out = out.replace('root', 'postgres')
    sys.stdout.write(out); sys.stderr.write(r.stderr); sys.exit(r.returncode)
sys.exit(0)
'''
STUBS = ('systemctl', 'runuser', 'pg_isready', 'ubnt-device-info', 'logger', 'findmnt', 'sleep',
         'pg_dump', 'pg_dumpall', 'pg_restore', 'psql', 'chown', 'stat')


def rewrite(text, root):
    pattern = '(?<![\\w/.-])(' + '|'.join(re.escape(p) for p in PATH_PREFIXES) + ')'
    return re.sub(pattern, lambda m: str(root) + m.group(1), text)


class Gateway:
    """A temporary root standing in for one gateway."""

    def __init__(self, test):
        self.root = Path(tempfile.mkdtemp(prefix='pgssd-'))
        test.addCleanup(self.close)
        self.ssd = self.root / 'volume1'
        self.ssd.mkdir()
        subprocess.run(['mount', '-t', 'tmpfs', 'tmpfs', str(self.ssd)], check=True)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        for name in STUBS:
            p = self.bin / name
            p.write_text(STUB)
            p.chmod(0o755)
        for d in ('etc/default/postgresql', 'etc/systemd/system', 'etc/cron.d', 'run', 'data'):
            (self.root / d).mkdir(parents=True)
        self.scripts = self.root / 'scripts'
        self.scripts.mkdir()
        for src in (OFFLOAD, BACKUP):
            dst = self.scripts / src.name
            dst.write_text(rewrite(src.read_text(), self.root))
            dst.chmod(0o755)
        self.save({'units': {}, 'gen': '14'})

    def close(self):
        # Unmount every mount under the root, deepest first.
        mounts = [line.split()[4] for line in Path('/proc/self/mountinfo').read_text().splitlines()]
        for m in sorted((m for m in mounts if m.startswith(str(self.root))), key=len, reverse=True):
            subprocess.run(['umount', '-l', m])
        shutil.rmtree(self.root, ignore_errors=True)

    def state(self):
        return json.loads((self.root / 'state.json').read_text())

    def save(self, s):
        (self.root / 'state.json').write_text(json.dumps(s))

    def update(self, **kw):
        s = self.state()
        s.update(kw)
        self.save(s)

    def cluster_dir(self, gen):
        return self.root / 'data' / 'postgresql' / gen / 'apps'

    def pgdata(self, gen):
        return self.cluster_dir(gen) / 'data'

    def firmware(self, gen, data='current'):
        """Define the <gen>-apps cluster the way UniFi OS does, with an initialized eMMC copy."""
        for f in (self.root / 'etc/default/postgresql').iterdir():
            f.unlink()
        cluster = self.cluster_dir(gen)
        (self.root / 'etc/default/postgresql' / f'{gen}-apps').write_text(
            f'PG_VERSION={gen}\nDIR={cluster}\nCLUSTER_NAME="apps"\nCLUSTER_PORT=5434\n')
        (cluster / 'conf').mkdir(parents=True, exist_ok=True)
        (cluster / 'conf' / 'postgresql.conf').write_text(f"data_directory = '{cluster / 'data'}'\n")
        (cluster / '.configured').touch()
        pg = cluster / 'data'
        (pg / 'global').mkdir(parents=True, exist_ok=True)
        (pg / 'PG_VERSION').write_text(gen + '\n')
        (pg / 'global' / 'pg_control').write_text('control\n')
        (pg / 'base.dat').write_text(data + '\n')
        os.chown(pg, 0, 0)
        self.update(gen=gen)

    def boot(self, gen):
        """The firmware starts the cluster on the eMMC copy and Network on it, before udm-boot."""
        s = self.state()
        s['units'] = {f'postgresql@{gen}-apps.service': 'active', 'unifi.service': 'active'}
        s['gen'] = gen
        self.save(s)
        (self.pgdata(gen) / 'postmaster.pid').write_text('1\n')

    def env(self):
        e = dict(os.environ)
        e['PATH'] = f'{self.bin}:/usr/sbin:/usr/bin:/sbin:/bin'
        e['PG_TEST_ROOT'] = str(self.root)
        return e

    def run(self, script, *args):
        return subprocess.run(['bash', str(self.scripts / script), *args], env=self.env(),
                              capture_output=True, text=True, timeout=120)

    def offload(self):
        return self.run(OFFLOAD.name)

    def mounted(self, path):
        return subprocess.run(['mountpoint', '-q', str(path)]).returncode == 0

    def unit_file(self):
        return self.root / 'etc/systemd/system/unifi-pg-ssd-sync.service'

    def shutdown(self, gen):
        """systemd at shutdown: stop Network, the cluster, then the sync unit (its ExecStop)."""
        s = self.state()
        s['units']['unifi.service'] = 'inactive'
        s['units'][f'postgresql@{gen}-apps.service'] = 'inactive'
        self.save(s)
        (self.pgdata(gen) / 'postmaster.pid').unlink(missing_ok=True)
        line = next(l for l in self.unit_file().read_text().splitlines() if l.startswith('ExecStop='))
        cmd = line.split('=', 1)[1].split()
        return subprocess.run(['bash', *cmd], env=self.env(), capture_output=True, text=True, timeout=120)

    def state_dir(self):
        return self.root / 'data' / 'unifi-pg-ssd'


class OffloadTests(unittest.TestCase):
    def first_offload(self, g, gen='14'):
        g.firmware(gen, data='v1')
        g.boot(gen)
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_first_offload_binds_marks_and_installs_the_sync_unit(self):
        g = Gateway(self)
        r = self.first_offload(g)
        self.assertTrue(g.mounted(g.pgdata('14')))
        self.assertEqual((g.ssd / 'postgresql-14-apps' / 'base.dat').read_text(), 'v1\n')
        marker = (g.state_dir() / '14-apps.ssd-active').read_text().split()
        self.assertEqual(marker[1], str(g.ssd / 'postgresql-14-apps'))
        unit = g.unit_file().read_text()
        self.assertIn('Before=postgresql@14-apps.service', unit)
        self.assertIn(f'RequiresMountsFor={g.ssd} {g.pgdata("14")}', unit)
        self.assertIn(f'ExecStop={g.state_dir() / "shutdown-sync.sh"} 14-apps {g.pgdata("14")} {g.ssd / "postgresql-14-apps"}', unit)
        self.assertEqual(g.state()['units']['unifi-pg-ssd-sync.service'], 'active')
        self.assertTrue(os.access(g.state_dir() / 'shutdown-sync.sh', os.X_OK))
        self.assertFalse(list((g.root / 'etc/systemd/system').glob('*.tmp*')))
        self.assertIn('Shutdown sync installed', r.stdout)

    def test_rerun_on_a_bound_gateway_reinstalls_the_unit_without_stopping_anything(self):
        g = Gateway(self)
        self.first_offload(g)
        g.unit_file().unlink()
        (g.root / 'events').write_text('')
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(g.unit_file().exists())
        events = (g.root / 'events').read_text().split('\n')
        self.assertFalse([e for e in events if e.startswith('stop ')])

    def test_shutdown_sync_copies_the_ssd_copy_to_the_emmc_and_writes_the_stamp(self):
        g = Gateway(self)
        self.first_offload(g)
        (g.pgdata('14') / 'base.dat').write_text('v2\n')       # writes on the SSD through the bind
        (g.pgdata('14') / 'new.dat').write_text('new\n')
        r = g.shutdown('14')
        self.assertIn('Synced', r.stdout, r.stdout + r.stderr)
        self.assertFalse(g.mounted(g.pgdata('14')))
        self.assertEqual((g.pgdata('14') / 'base.dat').read_text(), 'v2\n')   # now the eMMC copy
        self.assertEqual((g.pgdata('14') / 'new.dat').read_text(), 'new\n')
        stamp = (g.state_dir() / '14-apps.emmc-synced').read_text().split()
        self.assertEqual(stamp[1], str(g.ssd / 'postgresql-14-apps'))
        self.assertEqual(stat.S_IMODE(os.stat(g.pgdata('14')).st_mode), 0o700)

    def test_shutdown_sync_skips_while_the_cluster_runs(self):
        g = Gateway(self)
        self.first_offload(g)
        line = next(l for l in g.unit_file().read_text().splitlines() if l.startswith('ExecStop='))
        r = subprocess.run(['bash', *line.split('=', 1)[1].split()], env=g.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn('still running', r.stdout)
        self.assertTrue(g.mounted(g.pgdata('14')))
        self.assertFalse((g.state_dir() / '14-apps.emmc-synced').exists())

    def test_shutdown_sync_skips_after_an_unclean_stop(self):
        g = Gateway(self)
        self.first_offload(g)
        s = g.state()
        s['units']['postgresql@14-apps.service'] = 'failed'
        g.save(s)                                               # postmaster.pid stays behind
        line = next(l for l in g.unit_file().read_text().splitlines() if l.startswith('ExecStop='))
        r = subprocess.run(['bash', *line.split('=', 1)[1].split()], env=g.env(), capture_output=True, text=True)
        self.assertIn('did not stop cleanly', r.stdout)
        self.assertTrue(g.mounted(g.pgdata('14')))

    def test_next_boot_rebinds_and_clears_the_stamp_before_postgresql_starts_on_the_ssd(self):
        g = Gateway(self)
        self.first_offload(g)
        g.shutdown('14')
        self.assertTrue((g.state_dir() / '14-apps.emmc-synced').exists())
        g.boot('14')
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('SSD copy is authoritative', r.stdout)
        self.assertTrue(g.mounted(g.pgdata('14')))
        self.assertFalse((g.state_dir() / '14-apps.emmc-synced').exists())

    def upgraded_to_18(self, g, synced):
        """Offload on 14, then a firmware moves the apps cluster to 18 at the next boot."""
        self.first_offload(g)
        (g.pgdata('14') / 'base.dat').write_text('v2\n')
        if synced:
            g.shutdown('14')
        else:
            s = g.state()
            s['units'] = {}
            g.save(s)
            (g.pgdata('14') / 'postmaster.pid').unlink()
            subprocess.run(['umount', str(g.pgdata('14'))], check=True)
        emmc = (g.pgdata('14') / 'base.dat').read_text().strip()
        # The firmware upgrades the eMMC copy to 18 and deletes the 14 data, as /sbin/pg-cluster-upgrade did for main.
        shutil.rmtree(g.cluster_dir('14'))
        g.firmware('18', data=emmc)
        g.boot('18')

    def test_handover_after_a_synced_shutdown_offloads_18_and_retires_14(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=True)
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('moved the apps cluster from PostgreSQL 14 to 18', r.stdout)
        self.assertTrue(g.mounted(g.pgdata('18')))
        self.assertEqual((g.ssd / 'postgresql-18-apps' / 'base.dat').read_text(), 'v2\n')
        superseded = list(g.ssd.glob('postgresql-14-apps.superseded-*'))
        self.assertEqual(len(superseded), 1)
        self.assertEqual((superseded[0] / 'base.dat').read_text(), 'v2\n')
        self.assertFalse((g.ssd / 'postgresql-14-apps').exists())
        self.assertFalse((g.state_dir() / '14-apps.ssd-active').exists())
        retired = list(g.state_dir().glob('superseded-14-apps-*'))
        self.assertEqual(len(retired), 1)
        self.assertTrue((retired[0] / '14-apps.ssd-active').exists())
        self.assertTrue((retired[0] / '14-apps.emmc-synced').exists())
        self.assertTrue((g.state_dir() / '18-apps.ssd-active').exists())
        self.assertIn('ExecStop=', g.unit_file().read_text())
        self.assertIn(' 18-apps ', g.unit_file().read_text())

    def test_handover_without_a_stamp_changes_nothing(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        before = g.state()['units']
        r = g.offload()
        self.assertEqual(r.returncode, 1)
        self.assertIn('was not synced from the SSD at the last shutdown', r.stdout)
        self.assertEqual(g.state()['units'], before)
        self.assertTrue((g.ssd / 'postgresql-14-apps' / 'base.dat').exists())
        self.assertTrue((g.state_dir() / '14-apps.ssd-active').exists())
        self.assertFalse((g.state_dir() / '18-apps.ssd-active').exists())
        self.assertFalse(g.mounted(g.pgdata('18')))

    def test_upgrade_while_bound_hands_over_by_itself(self):
        g = Gateway(self)
        self.first_offload(g)
        (g.pgdata('14') / 'base.dat').write_text('v2\n')
        # A runtime upgrade reads the bound SSD copy, then deletes the old data through the bind.
        for p in list(g.pgdata('14').iterdir()):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        s = g.state()
        s['units'] = {}
        g.save(s)
        subprocess.run(['umount', str(g.pgdata('14'))], check=True)
        shutil.rmtree(g.cluster_dir('14'))
        g.firmware('18', data='v2')
        g.boot('18')
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('while the SSD copy was bound', r.stdout)
        self.assertTrue(g.mounted(g.pgdata('18')))
        self.assertEqual((g.ssd / 'postgresql-18-apps' / 'base.dat').read_text(), 'v2\n')
        self.assertFalse((g.state_dir() / '14-apps.ssd-active').exists())
        self.assertTrue((g.state_dir() / '18-apps.ssd-active').exists())

    def test_partly_damaged_old_copy_without_a_stamp_changes_nothing(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        (g.ssd / 'postgresql-14-apps' / 'global' / 'pg_control').unlink()
        r = g.offload()
        self.assertEqual(r.returncode, 1)
        self.assertIn('was not synced from the SSD', r.stdout)
        self.assertTrue((g.state_dir() / '14-apps.ssd-active').exists())

    def test_both_generations_defined_fails(self):
        g = Gateway(self)
        g.firmware('14')
        (g.root / 'etc/default/postgresql/18-apps').write_text('PG_VERSION=18\n')
        r = g.offload()
        self.assertEqual(r.returncode, 1)
        self.assertIn('Only one apps cluster generation is supported', r.stdout)

    def test_downgrade_marker_fails(self):
        g = Gateway(self)
        g.firmware('14')
        g.boot('14')
        g.state_dir().mkdir(parents=True)
        (g.state_dir() / '18-apps.ssd-active').write_text(f'2026-12-11T00:00:00Z {g.ssd}/postgresql-18-apps\n')
        r = g.offload()
        self.assertEqual(r.returncode, 1)
        self.assertIn('downgrade', r.stdout)

    def test_fresh_18_gateway_offloads_without_a_handover(self):
        g = Gateway(self)
        r = self.first_offload(g, gen='18')
        self.assertNotIn('moved the apps cluster', r.stdout)
        self.assertTrue(g.mounted(g.pgdata('18')))
        self.assertTrue((g.state_dir() / '18-apps.ssd-active').exists())

    def test_backup_pauses_while_a_handover_is_pending(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        r = g.run(BACKUP.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Backups are paused', r.stdout)
        self.assertTrue((g.root / 'etc/cron.d/postgresql-ssd-backup').exists())


if __name__ == '__main__':
    if os.geteuid() != 0:
        raise SystemExit('Run as root in a private mount namespace; see the module docstring.')
    unittest.main(verbosity=2)
