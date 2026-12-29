# postgresql-ssd-offload

**Script:** [`scripts/08-postgresql-ssd-offload.sh`](../scripts/08-postgresql-ssd-offload.sh)
**Compatibility:** UCG-Fiber/UCG-Max with NVMe SSD, PostgreSQL `14/apps` or `18/apps` (see [PostgreSQL generation change](#postgresql-generation-change)), port **5434**, UniFi Network in PostgreSQL mode. UCG-Max has not been hardware-verified.
**Risk level:** Medium - moves database I/O to a different device. Missing-SSD fallback may use stale eMMC data; it is not lossless recovery.

This is the PostgreSQL counterpart of [mongodb-ssd-offload](mongodb-ssd-offload.md). Network 11.0.81 migrates the Network app from MongoDB to PostgreSQL, so `06-mongodb-ssd-offload.sh` no longer covers the live database.

## Supported layout

Network must run in PostgreSQL mode (`-Dunifi.active.db.mode=postgresql`). The supported cluster layout is:

| Item | Value |
|---|---|
| Cluster definition | `/etc/default/postgresql/14-apps`: `DIR=/data/postgresql/14/apps`, `CLUSTER_PORT=5434`, `CLUSTER_ARGS="-o synchronous_commit=off -o wal_writer_delay=10000ms"` |
| Server unit | `postgresql@14-apps.service` (`pg_ctlcluster`, stops with `-m fast`), `Slice=app-db.slice` |
| Setup unit | `postgresql-cluster@14-apps.service`, oneshot, runs `/sbin/pg-cluster-setup` |
| On-disk layout | `/data/postgresql/14/apps/{.configured,conf/,data/}`. `/etc/postgresql/14/apps` is a symlink to `conf/`. |
| Stats temp | `/var/run/postgresql/14-apps.pg_stat_tmp` (tmpfs already) |

The UniFi OS core cluster (`14-main`, port 5432, `unifi-core`) is a separate cluster under `/data/postgresql/14/main`. This script does not touch it.

## What the script does

1. Model check: UCG-Fiber and UCG-Max only (same rule as `06`).
2. Takes a nonblocking run lock and validates PostgreSQL `14/apps`, port `5434`, configuration and the running data directory. Other layouts, PGDATA symlinks (including external WAL/tablespaces), and shared clusters are unsupported.
3. Waits up to 60 seconds for both connection readiness and an active apps systemd unit before checking identity and listing databases. Without an authority marker, an absent `unifi-network` database means there is nothing to offload.
4. Waits up to 60 seconds for the SSD (`/volume1`, `/volume/<uuid>/`, or the `/dev/md3` mount). If missing and PGDATA is unmounted, leaves services unchanged on eMMC and warns about stale data.
5. Stops `unifi.service`, then `postgresql@14-apps.service`, and confirms the postmaster is gone.
6. On first run, copies `data/` to `<ssd>/postgresql-14-apps/` through a temp dir.
7. Sets the SSD dir to `postgres:postgres`, mode `0700`, and bind-mounts it over `/data/postgresql/14/apps/data`.
8. Persists the copied data and authority marker `/data/unifi-pg-ssd/14-apps.ssd-active` before starting PostgreSQL on SSD.
9. Checks PostgreSQL readiness and identity, then starts Network and the previously active application dependents. Critical operations are checked; errors and catchable interrupts enter the same recovery path.

### Why only `data/` is bind-mounted

`/sbin/pg-cluster-setup` checks `$DIR/.configured` and the files in `$DIR/conf/`. If any is missing, it runs `rm -rf $DIR` and creates a new empty cluster. A bind mount over the whole cluster dir that came up without those files would delete the SSD copy. With only `data/` on the SSD, the files that `pg-cluster-setup` checks stay on the eMMC. The write load (`base/`, `pg_wal/`, checkpoints) moves with `data/`.

### Why a marker instead of an mtime check

`06` decides which MongoDB copy is current by comparing `WiredTiger.turtle` mtimes. That does not work for PostgreSQL. `postgresql@14-apps` starts on the eMMC copy at every boot, before `udm-boot` runs the script, and PostgreSQL rewrites `global/pg_control` on startup. The eMMC copy would look newer on every reboot, and an mtime check would overwrite the SSD data with the old eMMC snapshot each time.

The script uses the marker instead:

| Marker | SSD copy | Action |
|---|---|---|
| present | present | Bind the SSD copy. No copy, including after missing-SSD fallback. |
| absent | present | The eMMC copy is current. Move the SSD copy aside to `postgresql-14-apps.stale-<timestamp>` and re-migrate. |
| absent | absent | Migrate from the eMMC copy. |
| present | SSD mount unavailable | Leave unmounted eMMC operation unchanged, retain authority and warn. |
| present | SSD mounted but copy invalid/missing | Log an error and change no services. Do not replace newer data with the eMMC snapshot. Manual recovery required. |

Missing-SSD fallback favors availability, like `06`: the exposed eMMC database may be the original offload snapshot. When SSD returns, the next run rebinds the marked SSD copy automatically. Writes made only on eMMC during fallback are hidden, not merged or copied onto SSD; the underlying eMMC directory remains intact. A missing SSD underneath an existing bind is an error, not a live switch to eMMC.

Failure handling depends on where the run fails. Previous SSD copies are always preserved.

| Failure point | Result |
|---|---|
| Before the script stops the stack (layout, readiness, database list, marker checks) | No service changes. Network keeps running on the copy it has. The marker is kept, and the next run retries. |
| After the stop, during a first migration | Recover to eMMC after a confirmed shutdown, a successful unmount (if needed) and a durable marker removal. |
| After the stop, with SSD authority | Marker kept, stack left stopped for manual recovery. |
| After PostgreSQL is verified on the SSD (application start fails) | PostgreSQL stays up on the SSD. Start the applications manually. |

An existing, verified bind exits before any database check. A rerun on an offloaded gateway, for example a Network Optimizer redeploy, never stops services.

### Shutdown sync

After every verified bind, the script installs `unifi-pg-ssd-sync.service` and its helper `/data/unifi-pg-ssd/shutdown-sync.sh`. The unit does nothing at start. At shutdown it stops after `postgresql@<cluster>.service` and before the SSD and PGDATA unmount, and its helper copies the SSD PGDATA over the eMMC copy:

1. Checks the marker names the bound SSD copy, the cluster unit is inactive, `postmaster.pid` is gone (a clean stop) and `global/pg_control` exists. Any failed check logs and copies nothing.
2. Removes the stamp `/data/unifi-pg-ssd/<cluster>.emmc-synced`, unmounts the bind, and copies the SSD PGDATA with `cp -a` into a new directory beside the eMMC PGDATA (240 s limit), then swaps the two and deletes the old one. The eMMC needs free space for a second copy; without it, the helper copies nothing. `rsync` would copy less, but no firmware ships it.
3. Syncs and writes the stamp: UTC time and the SSD source.

At the next boot, the script removes the stamp before it starts PostgreSQL on the SSD. So the stamp exists only while the eMMC copy equals the SSD copy. A power loss, an unclean stop or a failed copy leaves no stamp. `/etc` does not survive a firmware upgrade; the script installs the unit again at every boot.

The sync exists for firmware that upgrades the apps cluster at boot, before the hook runs (see [PostgreSQL generation change](#postgresql-generation-change)). It also means Network starts on current data, not the offload snapshot, in the boot window before the bind. The copy adds shutdown time and eMMC writes: one full copy of PGDATA per clean shutdown.

**Verified (2026-12-11, production UCG-Fiber on UniFi OS 6.1.11 with SSD, PGDATA 268M), to vet the design before release:**

- On the bound gateway, 08 installed the unit without stopping any service. `systemctl show` reported `Before=postgresql@14-apps.service`, `After=` both mount units, `RequiresMountsFor=` both paths, and `TimeoutStopSec=5min`.
- With Network and the cluster stopped, stopping the unit ran the helper. It unmounted PGDATA, copied 268M to the eMMC in 9 s, swapped it in and wrote the stamp. All 2062 files of the eMMC copy matched the SSD copy by md5, with the same owner and mode, and no `.sync-*` directory was left behind.
- After the cluster and Network started on the eMMC copy, as at boot, 08 rebound the SSD copy, removed the stamp before PostgreSQL started, restarted Network and reinstalled the unit. Network was down for about 3 minutes in total.
- The shutdown order follows from the firmware: `ubnt-systool fwupdate` reboots through `/sbin/reboot`, a symlink to `systemctl`. No upgrade hook stops PostgreSQL or unmounts the SSD outside systemd. A poweroff hook arms a hardware watchdog for 900 s, more than the helper's 300 s limit. The same gateway's 6.1.11 upgrade reboot stopped the cluster, then unmounted the PGDATA bind, then the SSD, in systemd's order.
- Not exercised on hardware: the PostgreSQL 18 handover and load, because no firmware ships `18-apps`. CI covers them, including a run against real PostgreSQL 14 and 18.

**Limit:** this is not a boot interlock. Firmware may start Network on eMMC before late binding. Lock contention exits without changing services; skipped hooks and power loss can likewise expose stale eMMC data. Do not clear authority merely to get the app running.

### Known costs

- **Migration and offload boots stop and restart Network.** The bind mount cannot go under a running PostgreSQL.
- **Boot-window writes can be lost.** Network writes to eMMC before rebinding are hidden afterward; the window depends on firmware boot ordering.
- **Fallback can expose stale settings/history.** Returning SSD ends fallback on the next successful run and hides fallback-only writes. `09` preserves old archives until the authoritative bind is restored; neither fallback nor rebinding is lossless recovery.
- **Backups need separate verification.** `07` does not cover PostgreSQL; [09](postgresql-ssd-backup.md) provides daily SSD/weekly eMMC archives. Neither an SSD-local dump nor the old eMMC snapshot is a current off-device backup.
- **Total eMMC writes may not drop.** Moving PostgreSQL does not move application logs, the UniFi OS core cluster (`14/main`), firmware activity or other eMMC workloads. One field measurement (UCG-Fiber, Network 11.0.81, matched ~10.5 h windows) showed no drop in total `mmcblk0` writes after the offload: about 140 MiB/h before and 168 MiB/h after. On a second UCG-Fiber, the remaining load is mostly fsync-driven write amplification on application log files, and `14/main` wrote no WAL in the sample. See [the Network 11 write inventory](emmc-write-pressure.md#network-11-postgresql-write-inventory).

## Requirements

Require physical recovery access, a downloaded Console backup, a verified [off-device PostgreSQL backup](#manual-backup), and a maintenance window for the Network restart. The SSD needs space for a new PGDATA copy while retaining any previous copy. Confirm `unifi-network` is the only application database in `14/apps`; shared clusters and external WAL/tablespaces are unsupported.

[09](postgresql-ssd-backup.md) can capture the pre-offload backup while PostgreSQL is still on eMMC. Copy the archive off-device and verify a restore before migration.

### Retiring the MongoDB hooks

Moving `06` and `07` aside is not enough. While `06` is active, the current MongoDB data is on the SSD, and the eMMC copy under the bind mount is the snapshot from the first migration (5 months old on one production gateway). After the next reboot, the Network app's on-demand `mongod`, or a downgrade to Network 10.x, would find that old snapshot.

Use [`scripts/maintenance/mongodb-ssd-decommission.sh`](../scripts/maintenance/mongodb-ssd-decommission.sh) `--decommission`. It confirms the PostgreSQL backend, puts the newest MongoDB copy back on the eMMC, retires the hooks, cron and helper, restarts Network and deletes the SSD copies. See [mongodb-ssd-offload.md](mongodb-ssd-offload.md#decommissioning-after-the-postgresql-migration). Run it before you install `08`. Both stop `unifi.service`, so never run them at the same time.
### Check the layout

Confirm the database, space, SSD mount and service dependencies before installation:

```bash
cat /etc/default/postgresql/14-apps
du -sh /data/postgresql/14/apps/data
df -h /data
findmnt /dev/md3
pg_lsclusters
runuser -u postgres -- psql -X -w -h /var/run/postgresql -p 5434 -d postgres \
  -Atc "SELECT datname, pg_size_pretty(pg_database_size(datname)) FROM pg_database ORDER BY 1;"
systemctl cat unifi.service | grep -E '^(Requires|Wants|After|BindsTo|ExecStartPre)='
systemctl list-dependencies --reverse --plain postgresql@14-apps.service
ps -o args= -C unifi | tr ' ' '\n' | grep active.db.mode
```

Measure eMMC sectors written before and after over comparable intervals: `date -u; awk '$3=="mmcblk0"{print $10}' /proc/diskstats` (512 bytes per sector). PostgreSQL may not reproduce MongoDB's write-pressure pattern.

## Installation

Run the first migration manually before enabling boot persistence. The script takes **no arguments**, including `--dry-run`, and must be executed with Bash rather than sourced.

```bash
scp scripts/08-postgresql-ssd-offload.sh root@<gateway-ip>:/data/08-postgresql-ssd-offload.sh
ssh root@<gateway-ip> 'bash /data/08-postgresql-ssd-offload.sh'
```

After verifying the migration, install executable boot hooks in order:

```bash
ssh root@<gateway-ip> 'install -o root -g root -m 0700 /data/08-postgresql-ssd-offload.sh /data/on_boot.d/08-postgresql-ssd-offload.sh'
```

Install [09](postgresql-ssd-backup.md#installation-and-manual-use) afterward to recreate the backup cron at boot. The existing `udm-boot` service must be enabled; see [prerequisites](prerequisites.md).

The script logs to stdout and to syslog with tag `postgresql-ssd-offload` (`journalctl -t postgresql-ssd-offload`).

## Verification

On UniFi OS 6.2.6 and later, use `18` in place of `14` in these commands.

```bash
# Bind mount is active and comes from the SSD
findmnt /data/postgresql/14/apps/data
# SOURCE should be the SSD device, e.g. /dev/md3[/postgresql-14-apps]

# PostgreSQL reports the stock path (the bind mount is transparent to it)
runuser -u postgres -- psql -X -w -h /var/run/postgresql -p 5434 -d unifi-network -Atc 'SHOW data_directory;'

# Marker present
cat /data/unifi-pg-ssd/14-apps.ssd-active

# Network app is up and on PostgreSQL
systemctl is-active postgresql@14-apps unifi
ps -o args= -C unifi | tr ' ' '\n' | grep active.db.mode

# Writes go to the SSD copy: pg_wal files update in the last few minutes
ls -lt /data/postgresql/14/apps/data/pg_wal | head -5
```

Check that `14/main` is unchanged and Network shows current settings, clients and history. A manual rerun verifies the existing bind and marker and exits without stopping services or copying data.

Boot hooks must be **executable**. A non-executable `.sh` may be sourced by the runner, which is unsupported. To retire a hook, archive it outside the boot directory rather than changing its executable bit.

## Firmware Upgrade Safety

- **UniFi Network upgrades:** An intact bind keeps database schema changes on SSD. Changes to the database backend or cluster layout require compatibility review.
- **UniFi OS upgrades:** `/data/on_boot.d/`, the authority marker and SSD data persist. The boot hook reapplies the bind, and `09` reinstalls the backup cron. Keep a fresh off-device backup before upgrading.
- **Upgrades that change the cluster:** The script rejects unsupported layouts. A move of the apps cluster from PostgreSQL 14 to 18 is handled below; revert before any other upgrade that changes paths or setup behavior.
- **SSD missing at boot/manual execution:** With unmounted PGDATA, services are left unchanged on eMMC. Authority is retained, and the next successful run rebinds SSD without copying fallback eMMC data. Without authority, initial migration is skipped. An SSD failure while already bound does not automatically switch to eMMC.
- **Factory reset:** Wipes `/data`, including the marker and the eMMC copy. If the SSD copy survives, the next run finds no marker and moves it aside to a `.stale-` dir before it migrates the new eMMC data. Nothing is overwritten.

### PostgreSQL generation change

Network 11.1.65 and later prepare a PostgreSQL 18 apps cluster, `18-apps`, next to `14-apps`. UniFi OS ships `/etc/default/postgresql/<generation>-apps` only for the generation it runs. **UniFi OS 6.2.6 is the first firmware we checked that ships `18-apps`.** Its `postgresql-cluster-18-apps-upgrade.service` runs `/sbin/pg-cluster-upgrade` at boot: `pg_upgrade` from `/data/postgresql/14/apps` in copy mode, then it deletes the 14 data. The SSD is not bound at that point, so it reads the eMMC copy. Without the [shutdown sync](#shutdown-sync), that copy is the offload snapshot, and Network would come up on old data with no warning.

The scripts accept `14-apps` or `18-apps`, whichever the firmware defines; both at once is an error. The marker and the firmware's generation decide:

| Marker | Firmware defines | Stamp for the marker's copy | Action |
|---|---|---|---|
| `14-apps.ssd-active` | `18-apps` | present | The upgrade read current data. Move the SSD copy aside to `postgresql-14-apps.superseded-<timestamp>`, move the 14 marker and stamp to `/data/unifi-pg-ssd/superseded-14-apps-<timestamp>/`, then offload `18-apps` as a first migration. |
| `14-apps.ssd-active` | `18-apps` | absent, SSD 14 directory empty | The upgrade ran while the 14 copy was bound. Hand over, as above. |
| `14-apps.ssd-active` | `18-apps` | absent, SSD 14 copy is a PostgreSQL 14 data directory | `18-apps` may hold the offload snapshot. Load the current data into it (below), then hand over, as above. |
| `14-apps.ssd-active` | `18-apps` | absent, SSD 14 copy damaged (files, but no `global/pg_control` or a wrong `PG_VERSION`) | Log an error, change nothing. The SSD 14 copy and its marker stay. `09` pauses backups. |
| `18-apps.ssd-active` | `14-apps` | any | Downgrade. Log an error, change nothing. |

`unifi.service` pulls the upgrade in after `unifi-core`, later than `udm-boot` starts. So when the marker names an older generation and `/data/postgresql/18/apps/.configured` does not exist yet, 08 waits for the upgrade, up to 30 minutes. Hooks numbered after 08 wait too, on that one boot. If the upgrade unit fails, UniFi OS goes back to PostgreSQL 14 on the eMMC copy and tries again at the next boot; 08 logs an error and keeps the marker and the SSD copy.

08 reads the SSD 14 copy only after the SSD is mounted, and checks first that the marker names the copy on that SSD and that the old PGDATA is not mounted. With no SSD after the 60 s wait, it logs a warning, changes nothing and keeps the marker; the next run retries.

The upgrade may also come from the Network app package rather than UniFi OS: Protect owns its 9.6 to 14 upgrade (`/usr/bin/unifi-protect-db-cluster-upgrade`, package `unifi-protect`), run from a boot-time unit the same way. An upgrade that runs at package install, while the 14 copy is bound, reads the SSD copy and deletes it through the bind. Then `18-apps` is current, and the SSD 14 copy directory is empty. 08 treats an empty directory as this case and hands over by itself, as with a stamp. A copy that still has files is never handed over without a stamp or the load below.

**Loading the current data into `18-apps`.** This covers a missing stamp with an intact SSD 14 copy: power loss, an unclean stop, or a failed copy at the last shutdown. Every step logs, and all files stay in `<ssd>/unifi-pg-heal-<timestamp>/`.

1. The SSD needs free space for three times the SSD 14 copy.
2. If the PostgreSQL 14 binaries are still installed (a firmware that moves generations ships them for `pg_upgrade`), copy the SSD 14 copy into the heal directory and start a temporary PostgreSQL 14 server on that copy. It uses port 5499, a private socket and no TCP. The SSD 14 copy itself is never started or changed. `pg_dump` (the PostgreSQL 18 client) dumps `unifi-network`, then the server stops and the copy is deleted. Nothing is lost up to the last stop.
3. Otherwise, or if that fails, use the newest 09 archive that passes its checksums: SSD, then the weekly eMMC copy. Writes after that backup are lost, and the log says so.
4. Dump `18-apps` as it is, to `pre-heal-18-apps.dump`.
5. Stop Network and every other active service that depends on the cluster. Load the dump into `18-apps` in one transaction, then start the services again. The transaction first drops every application schema of `unifi-network` (all but `public` and the system schemas), then runs the dump as SQL (`pg_restore --clean --if-exists`, through `psql --single-transaction`). So a table or schema that `18-apps` gained after the firmware built it, for example from a Network migration, does not stay behind or block the load. Objects in `public` are replaced only as far as the dump names them. A failed load leaves `18-apps` unchanged, restarts Network, and keeps the SSD 14 copy and its marker.
6. Write the 14 stamp, so a rerun after a later failure hands over without loading the old copy again. Then hand over as with a stamp.

Network runs on the `18-apps` snapshot from boot until the load, so writes in that window are replaced. A load that fails (for example, a role the dump needs is missing in `18-apps`) needs a person: restore manually (see [Manual backup](#manual-backup), with `--cluster 18/apps`), then archive `14-apps.ssd-active` outside `/data/unifi-pg-ssd/` and run `08`. Delete the `.superseded-` copy and the heal directory only after Network is verified on PostgreSQL 18.

**Verified (2026-12-28), on a production UCG-Fiber and in a container.** The gateway upgraded from 6.1.12 to 6.2.6 with a stamp: 08 waited for the upgrade and handed over to 18 on the SSD. A load without a stamp ran only in the container. The container ran real systemd, PostgreSQL 14 and 18, 08 and 09, with the cluster scripts, units and definitions of the 6.1.12 and 6.2.6 images. Offload on 14, shutdown, switch to the 6.2.6 files, two boots. With a stamp: handover to 18 on the SSD, every row kept. Without one (container killed): the SSD 14 copy loaded into 18, then handover. Both passed with 08 started before the upgrade ended, and on the second boot 08 bound the SSD 18 copy again. See [compat-6.2.6.md](compat-6.2.6.md).

### Upgraded to 6.2.6 with an older 08

**Before the upgrade,** check the installed script. `0` means it is too old: replace it first.

```bash
grep -c UPGRADE_WAIT /data/on_boot.d/08-postgresql-ssd-offload.sh
```

What an older 08 does on the first boot of 6.2.6:

| Installed 08 | Network after the upgrade | Database |
|---|---|---|
| 2026-12-12 (`bcfabb7`) | Current data, if the shutdown sync wrote its stamp | On the eMMC, `09` fails |
| 2026-10-06 (`757823e`), no shutdown sync | **Old data, from the day of the offload** | On the eMMC, `09` fails |

**It is easy to miss.** The 2026-12-12 version logs `cluster 18-apps is not initialized` and exits 0. `systemctl --failed` can be empty. Check the mount instead:

```bash
findmnt /data/postgresql/18/apps/data             # no output: the database is on the eMMC
ls /data/unifi-pg-ssd/14-apps.emmc-synced         # the stamp: present, the upgrade read current data
journalctl -b -t postgresql-ssd-offload
```

**To fix it,** install the current 08 and 09 and run them. Network stops for about a minute, longer without a stamp.

```bash
scp scripts/08-postgresql-ssd-offload.sh scripts/09-postgresql-ssd-backup.sh root@<gateway-ip>:/data/on_boot.d/
ssh root@<gateway-ip> 'chmod 0700 /data/on_boot.d/0[89]-postgresql-ssd-*.sh'
ssh root@<gateway-ip> '/data/on_boot.d/08-postgresql-ssd-offload.sh && /data/on_boot.d/09-postgresql-ssd-backup.sh'
```

- **With the stamp:** 08 moves `18-apps` to the SSD as it is. Changes made since the upgrade stay.
- **Without the stamp:** 08 loads the SSD 14 copy into `18-apps`. **Changes made since the upgrade are replaced**, and stay only in `pre-heal-18-apps.dump`. Run it soon, and do not delete the SSD 14 copy or `14-apps.ssd-active` first.

With Network Optimizer, update it to v2.12.12 or later, then press Redeploy (or Update) on the PostgreSQL on SSD card.

## Reverting

**Follow this order. Do not delete the SSD copy until the Network app works on the eMMC.**

Copy the current, readable SSD data back; do not select the old eMMC snapshot unless explicitly accepting loss of all later changes. Check `df -h /data` first: eMMC needs room for a second copy. Use the verified SSD mount below. Run as one Bash block; any failure must leave services stopped for investigation. Do not reboot mid-revert.

```bash
bash <<'EOF'
set -euo pipefail
SSD_MOUNT="/volume/<verified-uuid>" # Or /volume1; confirm with findmnt.
GEN=14 # The generation in /etc/default/postgresql/<GEN>-apps: 14, or 18 after the move.
SSD_PG_DIR="$SSD_MOUNT/postgresql-$GEN-apps"
PG_DATA=/data/postgresql/$GEN/apps/data
STATE_DIR=/data/unifi-pg-ssd
test -f "$SSD_PG_DIR/global/pg_control"
test "$(cat "$SSD_PG_DIR/PG_VERSION")" = "$GEN"
exec 9>/run/postgresql-ssd-offload.lock
flock -n 9
systemctl stop unifi.service
systemctl stop postgresql@$GEN-apps.service
test ! -e "$PG_DATA/postmaster.pid"
case "$(systemctl is-active postgresql@$GEN-apps.service)" in
    inactive|failed) ;;
    *) echo "Cluster not stopped; aborting" >&2; exit 1 ;;
esac
if mountpoint -q "$PG_DATA"; then
    test "$(stat -c '%d:%i' "$PG_DATA")" = "$(stat -c '%d:%i' "$SSD_PG_DIR")"
    umount "$PG_DATA"
fi
ARCHIVE="/data/on_boot.d.disabled/postgresql-$(date +%Y%m%d%H%M%S)-$$"
mkdir -p "$ARCHIVE"
if [ -f /data/on_boot.d/08-postgresql-ssd-offload.sh ]; then
    mv /data/on_boot.d/08-postgresql-ssd-offload.sh "$ARCHIVE/"
fi
NEW_DATA=$(mktemp -d "$PG_DATA.revert.XXXXXX")
cp -a "$SSD_PG_DIR"/. "$NEW_DATA"/
chown postgres:postgres "$NEW_DATA"
chmod 0700 "$NEW_DATA"
sync -f "$NEW_DATA"
OLD_DATA="$PG_DATA.pre-revert-$(date +%Y%m%d%H%M%S)-$$"
test ! -e "$OLD_DATA"
mv -T "$PG_DATA" "$OLD_DATA"
mv -T "$NEW_DATA" "$PG_DATA"
sync -f "$PG_DATA"
rm -f "$STATE_DIR/$GEN-apps.ssd-active" "$STATE_DIR/$GEN-apps.emmc-synced"
sync -f "$STATE_DIR"
systemctl start postgresql@$GEN-apps.service
runuser -u postgres -- psql -X -w -v ON_ERROR_STOP=1 -h /var/run/postgresql -p 5434 \
    -d unifi-network -Atc 'SELECT 1;'
systemctl start unifi.service
systemctl is-active --quiet postgresql@$GEN-apps.service
systemctl is-active --quiet unifi.service
# The shutdown sync copies nothing without the marker; remove it anyway. Release
# the lock first: the unit's stop action waits up to 30 s for it.
exec 9>&-
systemctl stop unifi-pg-ssd-sync.service || true
rm -f /etc/systemd/system/unifi-pg-ssd-sync.service "$STATE_DIR/shutdown-sync.sh"
systemctl daemon-reload
printf 'Reverted; previous eMMC data retained at %s. Verify Network UI and 14/main.\n' "$OLD_DATA"
EOF
```

Keep the SSD copy and previous eMMC copy until application-level verification passes. Reverting to the pre-migration snapshot is a separate, explicitly lossy recovery decision.

### Recovering from a moved-aside copy

Choose the copy deliberately; there is no automatic merge of SSD and eMMC histories. Under the same run lock, stop Network and `14/apps`, confirm the postmaster exited, and unmount the verified bind. Preserve the current SSD directory under a new name before renaming the selected `.stale-*` copy to `postgresql-14-apps`.

Validate its PostgreSQL version, ownership and layout, then bind it directly over PGDATA. Write the marker identifying that canonical SSD path through a temporary file, sync it, rename it to `14-apps.ssd-active`, and sync the state filesystem **before** starting PostgreSQL. Start `postgresql@14-apps.service` directly, verify it at socket `/var/run/postgresql`, port `5434`, then start Network. Do not invoke `08` while PostgreSQL is stopped: its initial database gate requires a running cluster. A later rerun will verify the bind and marker.

## Manual backup

Use a completed [09 archive](postgresql-ssd-backup.md), copied off-device and restore-verified, or stream a custom-format dump and apps-cluster globals to a protected directory **on another machine**. Globals can contain password hashes; do not post dumps in issues. Also download a Console backup and save cluster config/service definitions.

```bash
# On the backup machine, in a private backup directory:
bash <<'EOF'
set -e
umask 077
ssh root@<gateway-ip> 'runuser -u postgres -- pg_dump --cluster 14/apps -w -h /var/run/postgresql -p 5434 -Fc unifi-network' \
  > unifi-network.dump.tmp
mv unifi-network.dump.tmp unifi-network.dump
ssh root@<gateway-ip> 'runuser -u postgres -- pg_dumpall --cluster 14/apps -w -h /var/run/postgresql -p 5434 --globals-only' \
  > apps-globals.sql.tmp
mv apps-globals.sql.tmp apps-globals.sql
EOF
```

Check command exit status, checksum the completed files, and verify a restore into an isolated compatible PostgreSQL instance with the required roles/owners. Listing the dump is not a restore test. Do not blindly replay globals into existing roles.

To restore to the existing apps database, stop Network but keep PostgreSQL running, confirm the target and roles, and use a dump readable by the PostgreSQL OS user:

```bash
runuser -u postgres -- pg_restore --cluster 14/apps -h /var/run/postgresql -p 5434 --exit-on-error \
  --single-transaction --clean --if-exists -d unifi-network /path/to/unifi-network.dump
```

Validate application data before restarting Network. Never target port `5432`. A verified isolated database restore does not establish full gateway application recovery.
