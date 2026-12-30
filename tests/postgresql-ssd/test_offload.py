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
                 '/run/', '/volume1', '/volume/', '/usr/lib/postgresql')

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
    if verb == 'is-failed':
        sys.exit(0 if units.get(unit) == 'failed' else 1)
    if verb == 'start':
        event('start ' + unit)
        if unit.startswith('postgresql@'):
            if s.get('fail_pg_start'): sys.exit(1)
            (pgdata(unit) / 'postmaster.pid').write_text('1\n')
        units[unit] = 'active'; save(); sys.exit(0)
    if verb == 'stop':
        event('stop ' + unit)
        if unit == 'postgresql.service':
            # Debian: every postgresql@ cluster is PartOf=postgresql.service.
            for u in [u for u in units if u.startswith('postgresql@')]:
                (pgdata(u) / 'postmaster.pid').unlink(missing_ok=True)
                units[u] = 'inactive'
        if unit.startswith('postgresql@'):
            (pgdata(unit) / 'postmaster.pid').unlink(missing_ok=True)
        units[unit] = 'inactive'; save(); sys.exit(0)
    if verb == 'list-dependencies':
        # What a production UCG-Fiber on 6.1.11 returns for postgresql@14-apps.
        gen = unit.split('@')[1].split('-')[0] if '@' in unit else '14'
        print(f'postgresql@{gen}-apps.service\n  postgresql-cluster@{gen}-apps.service\n  postgresql.service\n  unifi.service')
        sys.exit(0)
    if verb == 'daemon-reload':
        event('daemon-reload'); sys.exit(0)
    sys.exit(0)
if name == 'runuser':
    cmd = args[args.index('--') + 1:]
    if Path(cmd[0]).name != 'psql':
        if s.get('real_pg'):
            # Real PostgreSQL binaries must run as the postgres user.
            os.execv('/usr/sbin/runuser', ['runuser', *args])
        import subprocess
        sys.exit(subprocess.run(cmd).returncode)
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
if name in ('pg_ctl', 'pg_dump', 'pg_restore', 'postgres', 'psql'):
    def opt(flag):
        return args[args.index(flag) + 1] if flag in args else None
    if name == 'pg_ctl':
        if args[-1] == 'start':
            if s.get('fail_heal_start'): sys.exit(1)
            s['heal_server'] = opt('-D'); event('heal-start ' + opt('-D'))
        else:
            s.pop('heal_server', None); event('heal-stop')
        save(); sys.exit(0)
    if name == 'pg_dump':
        if opt('-p') == '5499':
            content = (Path(s['heal_server']) / 'base.dat').read_text()
        else:
            if s['units'].get('postgresql@%s-apps.service' % s['gen']) != 'active':
                sys.exit(1)
            content = (pgdata('postgresql@%s-apps.service' % s['gen']) / 'base.dat').read_text()
        Path(opt('-f')).write_text(content); sys.exit(0)
    if name == 'pg_restore':
        # 08 converts the dump to SQL; the load itself runs through psql.
        Path(opt('-f')).write_text(Path(args[-1]).read_text()); sys.exit(0)
    if name == 'psql':
        files = [args[i + 1] for i, a in enumerate(args) if a == '-f']
        if s.get('fail_restore'): sys.exit(3)
        if s['units'].get('postgresql@%s-apps.service' % s['gen']) != 'active':
            sys.exit(2)                     # no server on the cluster socket
        if '--single-transaction' not in args or 'DROP SCHEMA' not in Path(files[0]).read_text():
            sys.exit(3)
        event('restore while unifi ' + s['units'].get('unifi.service', 'inactive'))
        (pgdata('postgresql@%s-apps.service' % s['gen']) / 'base.dat').write_text(Path(files[-1]).read_text())
        sys.exit(0)
    sys.exit(0)
if name == 'sleep':
    # A parked SSD mounts during 08's wait, as an SSD that comes up late at boot.
    if s.get('ssd_parked'):
        import subprocess
        subprocess.run(['mount', '--move', s.pop('ssd_parked'), str(root / 'volume1')], check=True)
        save()
    # The firmware's upgrade oneshot ends during 08's wait: .configured, then the cluster starts.
    outcome = s.pop('upgrade_ends', None)
    if outcome == 'done':
        (root / 'data/postgresql/18/apps/.configured').touch()
        s['units']['postgresql@18-apps.service'] = 'active'; save()
    elif outcome:
        s['units']['postgresql-cluster-18-apps-upgrade.service'] = outcome; save()
    sys.exit(0)
if name in ('chown', 'stat'):
    # The test host has no postgres user: map it to root, both ways.
    import subprocess
    real = [a.replace('postgres:postgres', 'root:root') if name == 'chown' and not s.get('real_pg') else a for a in args]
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

    def __init__(self, test, real_pg=False):
        self.root = Path(tempfile.mkdtemp(prefix='pgssd-'))
        if real_pg:
            self.root.chmod(0o755)          # the postgres user must reach the SSD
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
        for gen in ('14', '18'):
            pgbin = self.root / 'usr/lib/postgresql' / gen / 'bin'
            if real_pg:
                pgbin.parent.mkdir(parents=True)
                pgbin.symlink_to(f'/usr/lib/postgresql/{gen}/bin')
                continue
            pgbin.mkdir(parents=True)
            for name in ('pg_ctl', 'pg_dump', 'pg_restore', 'postgres', 'psql'):
                (pgbin / name).write_text(STUB)
                (pgbin / name).chmod(0o755)
        self.scripts = self.root / 'scripts'
        self.scripts.mkdir()
        for src in (OFFLOAD, BACKUP):
            dst = self.scripts / src.name
            dst.write_text(rewrite(src.read_text(), self.root))
            dst.chmod(0o755)
        self.save({'units': {}, 'gen': '14', 'real_pg': real_pg})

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
        # As on a production gateway: the meta unit and the setup oneshot are active too.
        s['units'] = {f'postgresql@{gen}-apps.service': 'active', 'unifi.service': 'active',
                      'postgresql.service': 'active', f'postgresql-cluster@{gen}-apps.service': 'active'}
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

    def test_heal_without_a_stamp_loads_the_old_ssd_copy_into_18(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        self.assertEqual((g.pgdata('18') / 'base.dat').read_text(), 'v1\n')   # built from the stale eMMC copy
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Loaded the PostgreSQL 14 SSD copy into 18-apps', r.stdout)
        self.assertEqual((g.ssd / 'postgresql-18-apps' / 'base.dat').read_text(), 'v2\n')
        self.assertTrue(g.mounted(g.pgdata('18')))
        heal = list(g.ssd.glob('unifi-pg-heal-*'))
        self.assertEqual(len(heal), 1)
        self.assertEqual((heal[0] / 'unifi-network.dump').read_text(), 'v2\n')
        self.assertEqual((heal[0] / 'pre-heal-18-apps.dump').read_text(), 'v1\n')
        self.assertFalse((heal[0] / 'pgdata-14').exists())
        self.assertNotIn('heal_server', g.state())
        superseded = list(g.ssd.glob('postgresql-14-apps.superseded-*'))
        self.assertEqual((superseded[0] / 'base.dat').read_text(), 'v2\n')       # the kept copy was never started
        self.assertFalse((superseded[0] / 'postmaster.opts').exists())
        self.assertIn('restore while unifi inactive', (g.root / 'events').read_text())
        self.assertFalse((g.state_dir() / '14-apps.ssd-active').exists())

    def test_rerun_after_a_heal_does_not_load_the_old_copy_again(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        g.update(fail_pg_start=True)            # the offload after the heal fails and rolls back
        r = g.offload()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual((g.pgdata('18') / 'base.dat').read_text(), 'v2\n')
        g.update(fail_pg_start=False)
        (g.pgdata('18') / 'base.dat').write_text('v3\n')   # Network writes to 18-apps
        g.boot('18')
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((g.root / 'events').read_text().count('restore while'), 1)
        self.assertEqual((g.ssd / 'postgresql-18-apps' / 'base.dat').read_text(), 'v3\n')

    def write_backup(self, g, content, where='ssd'):
        stage = Path(tempfile.mkdtemp(dir=g.root))
        (stage / 'unifi-network.dump').write_text(content)
        (stage / 'apps-globals.sql').write_text('globals\n')
        sums = subprocess.run(['sha256sum', 'unifi-network.dump', 'apps-globals.sql'], cwd=stage,
                              capture_output=True, text=True, check=True).stdout
        (stage / 'SHA256SUMS').write_text(sums)
        (stage / 'completed-at').write_text('2026-12-11T07:30:00Z\n')
        if where == 'ssd':
            d = g.ssd / 'unifi-pg-backup'
            d.mkdir(exist_ok=True)
            subprocess.run(['tar', 'cf', str(d / 'unifi-pg.tar'), '-C', str(stage), '.'], check=True)
        shutil.rmtree(stage)

    def test_heal_falls_back_to_the_newest_backup_without_14_binaries(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        shutil.rmtree(g.root / 'usr/lib/postgresql/14')
        self.write_backup(g, 'backup\n')
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('the 09 backup completed at 2026-12-11T07:30:00Z', r.stdout)
        self.assertEqual((g.ssd / 'postgresql-18-apps' / 'base.dat').read_text(), 'backup\n')

    def test_heal_falls_back_when_the_temporary_server_fails(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        g.update(fail_heal_start=True)
        self.write_backup(g, 'backup\n')
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((g.ssd / 'postgresql-18-apps' / 'base.dat').read_text(), 'backup\n')
        heal = list(g.ssd.glob('unifi-pg-heal-*'))
        self.assertFalse((heal[0] / 'pgdata-14').exists())

    def test_failed_heal_restarts_network_and_keeps_the_old_copy(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        g.update(fail_restore=True)
        r = g.offload()
        self.assertEqual(r.returncode, 1)
        self.assertIn('Could not load the current data into 18-apps', r.stdout)
        self.assertEqual(g.state()['units']['unifi.service'], 'active')
        self.assertEqual((g.pgdata('18') / 'base.dat').read_text(), 'v1\n')
        self.assertTrue((g.ssd / 'postgresql-14-apps' / 'base.dat').exists())
        self.assertTrue((g.state_dir() / '14-apps.ssd-active').exists())
        self.assertFalse(g.mounted(g.pgdata('18')))

    def test_heal_refuses_a_damaged_old_copy(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        (g.ssd / 'postgresql-14-apps' / 'global' / 'pg_control').unlink()
        before = g.state()['units']
        r = g.offload()
        self.assertEqual(r.returncode, 1)
        self.assertIn('is not a PostgreSQL 14 data directory', r.stdout)
        self.assertEqual(g.state()['units'], before)
        self.assertTrue((g.state_dir() / '14-apps.ssd-active').exists())

    def park_ssd(self, g):
        parked = g.root / 'parked'
        parked.mkdir()
        subprocess.run(['mount', '--move', str(g.ssd), str(parked)], check=True)
        return parked

    def test_heal_waits_for_an_ssd_that_mounts_late(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        g.update(ssd_parked=str(self.park_ssd(g)))      # not mounted when 08 starts
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Loaded the PostgreSQL 14 SSD copy into 18-apps', r.stdout)
        self.assertEqual((g.ssd / 'postgresql-18-apps' / 'base.dat').read_text(), 'v2\n')

    def test_generation_change_without_the_ssd_keeps_the_marker_and_changes_nothing(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        self.park_ssd(g)                                # never mounts
        before = g.state()['units']
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('the 14-apps SSD copy cannot be read', r.stdout)
        self.assertNotIn('is not a PostgreSQL 14 data directory', r.stdout)
        self.assertEqual(g.state()['units'], before)
        self.assertTrue((g.state_dir() / '14-apps.ssd-active').exists())

    def test_heal_checks_the_marker_path_before_it_loads(self):
        g = Gateway(self)
        self.upgraded_to_18(g, synced=False)
        marker = g.state_dir() / '14-apps.ssd-active'
        elsewhere = g.root / 'elsewhere'
        shutil.copytree(g.ssd / 'postgresql-14-apps', elsewhere)
        marker.write_text(f'2026-12-01T00:00:00Z {elsewhere}\n')
        r = g.offload()
        self.assertEqual(r.returncode, 1)
        self.assertIn('marker names', r.stdout)
        self.assertNotIn('restore while', (g.root / 'events').read_text() if (g.root / 'events').exists() else '')
        self.assertEqual((g.pgdata('18') / 'base.dat').read_text(), 'v1\n')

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

    def upgrade_running(self, g, synced, **kw):
        """udm-boot runs 08 while the firmware still upgrades 14-apps to 18-apps."""
        self.upgraded_to_18(g, synced=synced)
        (g.cluster_dir('18') / '.configured').unlink()
        s = g.state()
        s['units'].pop('postgresql@18-apps.service')
        s.update(kw)
        g.save(s)

    def test_handover_waits_for_an_upgrade_that_is_still_running(self):
        g = Gateway(self)
        self.upgrade_running(g, synced=True, upgrade_ends='done')
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Waiting for UniFi OS to upgrade the apps cluster', r.stdout)
        self.assertTrue(g.mounted(g.pgdata('18')))
        self.assertTrue((g.state_dir() / '18-apps.ssd-active').exists())
        self.assertFalse((g.state_dir() / '14-apps.ssd-active').exists())

    def test_heal_waits_for_an_upgrade_that_is_still_running(self):
        g = Gateway(self)
        self.upgrade_running(g, synced=False, upgrade_ends='done')
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Loaded the PostgreSQL 14 SSD copy into 18-apps', r.stdout)
        self.assertEqual((g.ssd / 'postgresql-18-apps' / 'base.dat').read_text(), 'v2\n')

    def test_failed_upgrade_keeps_the_marker_and_changes_nothing(self):
        g = Gateway(self)
        self.upgrade_running(g, synced=True, upgrade_ends='failed')
        r = g.offload()
        self.assertEqual(r.returncode, 1)
        self.assertIn('postgresql-cluster-18-apps-upgrade.service failed', r.stdout)
        self.assertTrue((g.state_dir() / '14-apps.ssd-active').exists())
        self.assertTrue((g.state_dir() / '14-apps.emmc-synced').exists())
        self.assertTrue((g.ssd / 'postgresql-14-apps' / 'base.dat').exists())
        self.assertFalse(g.mounted(g.pgdata('18')))
        self.assertEqual(g.state()['units'].get('unifi.service'), 'active')

    def test_upgrade_that_never_ends_times_out_and_changes_nothing(self):
        g = Gateway(self)
        self.upgrade_running(g, synced=True)
        script = g.scripts / OFFLOAD.name
        script.write_text(re.sub(r'(?m)^UPGRADE_WAIT=\d+', 'UPGRADE_WAIT=1', script.read_text()))
        r = g.offload()
        self.assertEqual(r.returncode, 1)
        self.assertIn('18-apps is not ready after 1s', r.stdout)
        self.assertTrue((g.state_dir() / '14-apps.ssd-active').exists())
        self.assertFalse(g.mounted(g.pgdata('18')))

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


def real_pg_available():
    import pwd
    try:
        pwd.getpwnam('postgres')
    except KeyError:
        return False
    return all(Path(f'/usr/lib/postgresql/{g}/bin/{b}').exists()
               for g in ('14', '18') for b in ('postgres', 'pg_ctl', 'initdb', 'psql', 'pg_dump', 'pg_restore'))


SCHEMA = '''
CREATE SCHEMA config AUTHORIZATION unifi_network_admin;
CREATE SCHEMA stats AUTHORIZATION unifi_network_admin;
SET ROLE unifi_network_admin;
CREATE TABLE config.settings (k text PRIMARY KEY, v text NOT NULL);
CREATE TABLE stats.samples (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), value double precision);
'''


@unittest.skipUnless(real_pg_available() or os.environ.get('PG_REAL_REQUIRED'),
                     'needs PostgreSQL 14 and 18 from apt.postgresql.org and a postgres user')
class RealPostgresTests(unittest.TestCase):
    """The heal against real PostgreSQL: a temporary 14 server on a copy of the SSD copy,
    pg_dump with the 18 client, pg_restore into a running 18 server. systemd stays stubbed.
    The fixture mirrors a real unifi-network: owner unifi_network_admin, own schemas, C.UTF-8."""

    def pg(self, gen, *args):
        r = subprocess.run(['runuser', '-u', 'postgres', '--', f'/usr/lib/postgresql/{gen}/bin/{args[0]}', *args[1:]],
                           capture_output=True, text=True, cwd='/')
        if r.returncode != 0:
            logs = ''.join(p.read_text() for p in Path('/tmp').glob('pgreal-*/*.log'))
            self.fail(f'{args[0]} {" ".join(args[1:])} exited {r.returncode}\n{r.stdout}\n{r.stderr}\n{logs}')
        return r

    def start(self, gen, data, sock, port, log):
        self.pg(gen, 'pg_ctl', '-D', str(data), '-w', '-l', str(log), '-o', f"-p {port} -k {sock} -c listen_addresses=''", 'start')

    def initdb(self, gen, data):
        data.mkdir(mode=0o700)
        shutil.chown(data, 'postgres', 'postgres')
        self.pg(gen, 'initdb', '-D', str(data), '-E', 'UTF8', '--locale=C.UTF-8', '-A', 'trust')

    def sql(self, gen, sock, port, db, text):
        return self.pg(gen, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-h', str(sock), '-p', str(port), '-d', db,
                       '-Atc', text).stdout.strip()

    def populate(self, gen, sock, port, site):
        self.sql(gen, sock, port, 'postgres', 'CREATE ROLE unifi_network_admin LOGIN')
        self.sql(gen, sock, port, 'postgres', 'CREATE DATABASE "unifi-network" OWNER unifi_network_admin')
        self.pg(gen, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-h', str(sock), '-p', str(port), '-d', 'unifi-network',
                '-c', SCHEMA + f"INSERT INTO config.settings VALUES ('site', '{site}');"
                + "INSERT INTO stats.samples (value) SELECT g FROM generate_series(1, 5000) g;")

    def tree_digest(self, path):
        import hashlib
        h = hashlib.sha256()
        for p in sorted(path.rglob('*')):
            if p.is_file():
                h.update(str(p.relative_to(path)).encode())
                h.update(p.read_bytes())
        return h.hexdigest()

    def test_heal_loads_the_real_14_copy_into_a_real_18_cluster(self):
        self.assertTrue(real_pg_available(), 'PG_REAL_REQUIRED is set, but PostgreSQL 14 and 18 are not installed')
        g = Gateway(self, real_pg=True)
        work = Path(tempfile.mkdtemp(prefix='pgreal-'))
        work.chmod(0o755)
        shutil.chown(work, 'postgres', 'postgres')    # fixture sockets and logs
        self.addCleanup(shutil.rmtree, work, True)

        # The SSD 14 copy: current data, cleanly stopped, as at the last shutdown.
        old = g.ssd / 'postgresql-14-apps'
        self.initdb('14', old)
        self.start('14', old, work, 5498, work / 'fixture14.log')
        self.populate('14', work, 5498, 'current')
        self.sql('14', work, 5498, 'unifi-network', "UPDATE config.settings SET v = 'current'")
        self.pg('14', 'pg_ctl', '-D', str(old), '-m', 'fast', '-w', 'stop')
        before = self.tree_digest(old)

        # 18-apps as the firmware built it from the stale eMMC snapshot, running on the cluster's socket.
        new = work / 'pg18'
        self.initdb('18', new)
        sock = Path('/var/run/postgresql')
        self.start('18', new, sock, 5434, work / 'fixture18.log')
        self.addCleanup(lambda: self.pg('18', 'pg_ctl', '-D', str(new), '-m', 'immediate', '-w', 'stop'))
        self.populate('18', sock, 5434, 'stale')
        # Network migrated 18-apps after the firmware built it: objects the 14 dump does not name.
        self.pg('18', 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-h', str(sock), '-p', '5434', '-d', 'unifi-network', '-c',
                'SET ROLE unifi_network_admin; CREATE TABLE config.added_later (id int PRIMARY KEY);'
                'CREATE SCHEMA later; CREATE TABLE later.t (id int REFERENCES config.added_later);'
                "CREATE VIEW stats.v AS SELECT count(*) FROM stats.samples;")

        g.state_dir().mkdir(parents=True)
        (g.state_dir() / '14-apps.ssd-active').write_text(f'2026-12-01T00:00:00Z {old}\n')
        g.firmware('18', data='stale')
        g.boot('18')
        r = g.offload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Loaded the PostgreSQL 14 SSD copy into 18-apps', r.stdout)

        self.assertEqual(self.sql('18', sock, 5434, 'unifi-network', "SELECT v FROM config.settings WHERE k = 'site'"), 'current')
        self.assertEqual(self.sql('18', sock, 5434, 'unifi-network', 'SELECT count(*) FROM stats.samples'), '5000')
        self.assertEqual(self.sql('18', sock, 5434, 'unifi-network',
                                  "SELECT DISTINCT pg_get_userbyid(relowner) FROM pg_class WHERE relnamespace = 'config'::regnamespace"),
                         'unifi_network_admin')
        # Exactly the dump's schemas and tables: nothing that 18-apps gained is left behind.
        self.assertEqual(self.sql('18', sock, 5434, 'unifi-network',
                                  "SELECT string_agg(nspname, ',' ORDER BY nspname) FROM pg_namespace "
                                  "WHERE nspname !~ '^pg_' AND nspname <> 'information_schema'"), 'config,public,stats')
        self.assertEqual(self.sql('18', sock, 5434, 'unifi-network',
                                  "SELECT string_agg(c.oid::regclass::text, ',' ORDER BY 1) FROM pg_class c "
                                  "WHERE relkind IN ('r', 'v') AND relnamespace IN ('config'::regnamespace, 'stats'::regnamespace)"),
                         'config.settings,stats.samples')
        heal = list(g.ssd.glob('unifi-pg-heal-*'))[0]
        self.assertTrue((heal / 'pre-heal-18-apps.dump').stat().st_size > 0)
        self.assertFalse((heal / 'load.sql').exists())
        self.assertFalse((heal / 'pgdata-14').exists())
        superseded = list(g.ssd.glob('postgresql-14-apps.superseded-*'))[0]
        self.assertEqual(self.tree_digest(superseded), before)     # the kept copy was never started
        self.assertNotIn('heal_server', g.state())


if __name__ == '__main__':
    if os.geteuid() != 0:
        raise SystemExit('Run as root in a private mount namespace; see the module docstring.')
    unittest.main(verbosity=2)
