# UniFi OS 6.2.6 Compatibility Verification

**Result: compatible on UCG-Fiber and UCG-Max. 08 needs the version that waits for the PostgreSQL 18 upgrade.** Static checks of each model's own image on 2026-12-28, a container rehearsal of the PostgreSQL upgrade, and a read-only live check of a production UCG-Fiber with SSD (08 + 09 + 15) through the upgrade from 6.1.12. Baseline: the 6.1.12 image of the same model.

6.2.6 is the first 6.2.x image checked, and **the first firmware that moves the apps cluster to PostgreSQL 18**. See [PostgreSQL 14 to 18](#postgresql-14-to-18) before upgrading a gateway that runs 08.

| | UCG-Fiber | UCG-Max |
|---|---|---|
| Build | `UCGF.ipq9574.v6.2.6.4936fa7.261223.1046` | `UCGMAX.ipq5322.v6.2.6.4936fa7.261223.1043` |
| `.bin` md5 | `a95fd41205c76e37c9c639b4c8122601` (963,681,631 bytes) | `5fb8a434f8db01a074c03496e19058f7` (847,506,255 bytes) |
| Rootfs offset | `16175574` | `15776314` |
| vermagic | `5.4.213-ui-ipq9574 SMP preempt mod_unload aarch64`, unchanged | `5.4.213-ui-ipq5322 SMP preempt mod_unload aarch64`, unchanged |

| Tweak | UCG-Fiber | UCG-Max |
|---|---|---|
| 19 + 20 SGMII+ | ✓ Static. `qca-ssdk.ko` changed code in two functions, neither on the uniphy path (below). Both device trees byte-identical | N/A (`ipq5322` kernel) |
| 06 + 07 MongoDB | ✓ `mongod`, `mongodump`, `unifi-mongodb.service`, `/etc/default/unifi` identical to 6.1.12 | ✓ Same |
| 08 + 09 PostgreSQL | ✓ With the 08 that waits for the upgrade. `18-apps` has the layout 08 and 09 expect (18 / apps / `/data/postgresql/18/apps` / 5434) | ✓ Same files |
| `mongodb-ssd-decommission.sh` | ✓ Dependencies unchanged (`unifi-mongodb.service`, port 5434) | ✓ Same |
| 10 journald | ✓ `journald.conf` and `syslog-ng/` identical to 6.1.12 | ✓ Same |
| 15 fan | ✓ `ufcd.service` identical; `ufcd` and `sdb_client.so` `.text` identical. `ustd` 6.2.2 changed `uhwd`, `config.so` and `hdl.so`: script 15 works live (below) | ✓ Same files |

## PostgreSQL 14 to 18

- `/etc/default/postgresql/14-apps` and `14-main` are gone; `18-apps` and `18-main` replace them. `postgresql-18` 18.7 is new. The 14 binaries stay (14.25, identical).
- `/sbin/pg-cluster-upgrade` upgrades `main`, then `apps`, once per boot. It stops the 14 cluster, runs `pg_upgrade` in copy mode, writes `.configured`, then deletes the 14 data. If it fails, it goes back to 14 and tries again at the next boot.
- It reads the **eMMC** copy, because it runs before 08 binds the SSD. The [shutdown sync](postgresql-ssd-offload.md#shutdown-sync) keeps that copy current.
- `unifi.service` pulls in the apps upgrade, after `unifi-core`. `udm-boot` starts earlier. **08 before this round found no initialized `18-apps` cluster and exited**: Network stayed on the eMMC with 09 paused until the next run of 08. No data was lost if the shutdown sync had run. Without it, the next boot replaced what Network wrote in between (kept in `pre-heal-18-apps.dump`). 08 now waits for the upgrade. To find and fix a gateway in that state, see [Upgraded to 6.2.6 with an older 08](postgresql-ssd-offload.md#upgraded-to-626-with-an-older-08).

| Rehearsal (6.2.6 scripts and units, real PostgreSQL 14 and 18) | Result |
|---|---|
| Clean shutdown, 08 starts after the upgrade | ✓ Handover to 18 on the SSD, all rows kept |
| Clean shutdown, 08 starts before the upgrade | ✓ 08 waits, then the same |
| Killed, no stamp, 08 starts after the upgrade | ✓ SSD 14 copy loaded into 18, then handover |
| Killed, no stamp, 08 starts before the upgrade | ✓ 08 waits, then the same |
| Second boot, all four | ✓ SSD 18 copy bound, shutdown sync ran on 18, backups valid |

The rehearsal keeps `/etc/postgresql/14` across the upgrade, as a production UCG-Fiber does. `pg_upgrade` needs it: the 14 config names `hba_file` there.

### Live check

2026-12-28, production UCG-Fiber with SSD, 6.1.12 to 6.2.6. 10 and SGMII+ are not deployed there.

| Tweak | Live |
|---|---|
| 08 | ✓ The shutdown sync wrote the stamp before the reboot. 08 waited 75 s for the upgrade, took the handover path, and bound `18-apps` from the SSD (249 MB). PostgreSQL 18.7, `unifi-network` 208 MB (210 MB on 14). `unifi`, the shutdown sync unit and `udm-boot` active, no failed units |
| 09 | ✓ Current cluster and both archives validated, cron installed. Both archives are still from PostgreSQL 14: no backup of 18 had run yet |
| 15 | ✓ `BEFORE` stock, `AFTER` tuned (65/55/85/90), `ufcd` restarted after the write, 4 `fan_ctrl_sm` maps. Actuator: CPU 77.6 °C, PWM 89 against the 38 floor |

**Network starts later on the first boot after a firmware change.** `unifi.service` is ordered after `ubnt-dpkg-restore.service`, which reinstalls the console's applications. 08 had the SSD bound 2 min 47 s after boot, then waited 3 min 37 s in `systemctl start unifi.service` for that reinstall. 09 and 15 ran after it. This is firmware ordering, with or without the tweak.

### Contributor report

2026-12-29, UCG-Fiber with SSD, 6.1.11 to 6.2.6, with the 2026-12-12 scripts (`bcfabb7`) installed. Reported to us, not captured by us.

| Tweak | Reported |
|---|---|
| 08, 2026-12-12 | ✗ The shutdown sync wrote the stamp. 08 then ran 85 s after boot, before the apps upgrade (138 to 176 s), and exited 0 with `cluster 18-apps is not initialized`. Network ran from the eMMC |
| 09 | ✗ Preflight failed on that boot, so `udm-boot` exited 123. `systemctl --failed` did not list it |
| 08, current (`c6dd88b`), run by hand | ✓ Found the stamp and moved 18 to the SSD, Network down about 54 s. A PostgreSQL 18 backup ran after it. Not yet tested there: a reboot, and a detailed data compare |
| SGMII+, hold mode | ✓ 2.5G after about 95 s, PPPoE up at 116 s, no oops |

## Kernel and modules

- UCG-Fiber `Image`: built 2026-12-23, same GCC. SIP conntrack moved into a new module, `nf_conntrack_sip.ko` (363 modules, 347 on UCG-Max). New Arm timer erratum code (858921). The RTL8261 PHY driver adds a USXGMII link recovery (`phy_8261_usxgmii_link_recover`), and `rtl8372_link_poll` changed.
- `qca-ssdk.ko` (`f325544b…`): `qca_mht_hw_init` now sets port VLAN membership for the CPU, LAN and WAN ports instead of calling `ssdk_portvlan_init`. `qca_mht_sw_mac_polling_task` differs only in log line numbers. Symbol table and `.data` identical; `0x690`/`0x6d0` `sfp_read_status` encodings identical.
- Other modules with changed code, both models: `qca-nss-ppe`, `ecm`, `qca-nss-sfe`, `tdts`, `t_miner`, `xt_dyn_random`. None is on a tweak path.

## Userland

- UCG-Fiber: 585 packages (581 in 6.1.12). `unifi-core` 6.2.12, bundled Network 11.1.65, `ustd` 6.2.2, `node24` 24.24.0. New: `postgresql-18`, `postgresql-client-18`, `chronyd`, `unifi-matter-controller`, `liburing2`.
- `/etc/cron.d` identical to 6.1.12. systemd no longer acts on `/etc/fstab` (vendor generator override); no tweak uses it.
- Every package common to both models has the same version.

Working files: `~/fw-626-ucgf/`, `~/fw-626-ucgmax/`, scripts `~/tools-626/` on the NAS.
