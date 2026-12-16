# UniFi OS 6.1.11 Compatibility Verification

**Result: compatible on UCG-Fiber, UCG-Max, UXG-Fiber and UXG-Max.** UCG-Fiber: static check of its image, and read-only live checks on two production UCG-Fiber gateways, on 2026-12-11: one without SSD (10 + 15), one with SSD (08 + 09 + 15). UCG-Max: static check of its own image, on 2026-12-11. UXG-Fiber: static check of its own image and a read-only live check on a production UXG-Fiber (SGMII+ + 10 + 15), on 2026-12-16. UXG-Max: static check of its own image, on 2026-12-16.

- [UCG-Fiber](#ucg-fiber)
- [UCG-Max](#ucg-max)
- [UXG-Fiber](#uxg-fiber)
- [UXG-Max](#uxg-max)

## UCG-Fiber

| | |
|---|---|
| Build | `UCGF.ipq9574.v6.1.11.271b1ce.261209.1425` |
| `.bin` md5 | `65c84e441d98b8b89384c38943ffd54e` (948,933,294 bytes) |
| Rootfs | zstd squashfs at offset `16176082`, 52,409 inodes |
| Kernel | `#5.4.213 SMP PREEMPT Wed Dec 9 14:29:28 CST 2026` (rebuilt, two functions changed), GCC 14.2.0-19 |
| vermagic | `5.4.213-ui-ipq9574 SMP preempt mod_unload aarch64`, unchanged. No module rebuild. |
| Baseline | 6.1.7 UCG-Fiber image |

| Tweak | Static (UCG-Fiber image) | Live (UCG-Fiber) |
|---|---|---|
| 19 + 20 SGMII+ | ✓ `qca-ssdk.ko` differs from 6.1.7 only in its build timestamp and Jenkins header paths: `.text`, `.data`, `.rodata` and the symbol table (9,671 entries) are identical, so the 10 symbols and the `0x690`/`0x6d0` cache offsets are intact by construction. Both device trees byte-identical; default configuration still `ucgfiber-2`. Kernel symbol set identical (36,178), and no function the module uses changed | Not run (neither gateway runs SGMII+) |
| 06 + 07 MongoDB | ✓ `mongod`, `mongodump`, `unifi-mongodb.service`, `/etc/default/unifi` identical to 6.1.7 | N/A (neither gateway runs 06 + 07) |
| 08 + 09 PostgreSQL | ✓ `/etc/default/postgresql/14-apps` (14 / apps / `/data/postgresql/14/apps` / 5434), `pg-cluster-setup`, `usr/lib/postgresql/14/`, `usr/share/postgresql-common/`, `/etc/postgresql*`, the units and both `14-apps` drop-ins identical to 6.1.7. No new `14-apps` reference | ✓ See below |
| `mongodb-ssd-decommission.sh` | ✓ Its dependencies are covered by the 06 + 07 and 08 + 09 rows | Not run |
| 10 journald | ✓ `journald.conf` and the `syslog-ng/` tree identical to 6.1.7 | ✓ See below |
| 15 fan | ✓ `ufcd.service` identical. `ustd` rebuilt (still 6.1.1): `ufcd` and `uhwd` differ only in `.rodata`, `.text` identical; all 12 `statusdb` modules, `sdb_client.so` included, `.text`-identical to 6.1.7, where script 15 ran live | ✓ See below |

### Kernel

The decompressed `Image` keeps its size (13,398,024 bytes) and its kallsyms set (36,178 entries). The per-function compare finds two code changes:

| Function | Change |
|---|---|
| `nf_ct_frag6_gather` | One instruction shorter (IPv6 conntrack fragment reassembly). Its 4-byte shrink moves every function after it until the next padding boundary, which accounts for most of the 449,509 differing `Image` bytes |
| `psci_sys_poweroff` | Ends in a `wfi` loop instead of returning |

Neither touches phylib, the SerDes, workqueues or the structures the SGMII+ module reads. `MODVERSIONS` is still off.

### Modules

Same 362-module set as 6.1.7. 332 are byte-identical. Of the 30 that changed md5, 25 differ only in strings or provenance (`qca-ssdk.ko` and `qca-nss-dp.ko` included). Five changed code, none on the SGMII+ path:

- `qca-nss-ppe.ko`, `qca-nss-ppe-vlan.ko`: VLAN rule and instance handling (`ppe_drv_vlan_ingress_rule_action_set_vp`, `nss_ppe_vlan_mgr_instance_deref`).
- `qca-mcs.ko`: multicast snooping (`mc_attach`, `mc_convert`, `mc_do_router_flood`).
- `nf_nat.ko`: `nf_nat_setup_info` +12 bytes.
- `ubnthal.ko`: `systeminfo_dump` and `system_init` grow, and new device-activation functions are added. `ubnt-device-info` still carries `model_short`.

### Userland

581 packages, as in 6.1.7. 37 changed version, mostly Debian security maintenance (`libc6` deb13u6, `openssl` 3.5.10, `dbus` 1.16.6, `passwd`/`login.defs`) and UniFi components (`unifi-core` 6.1.43, `uos-agent` 6.1.15, `ulp-go`, `uid-agent`, `udapi-server`, `unifi-hal`, `ustd` rebuild). `postgresql-14` (14.25), `postgresql-common` (297), `libpq5`, `mongod` (3.6.23), `python3`, `systemd`, `syslog-ng` and `nginx` did not change. The unit set (416), every unit file, `/etc/systemd` and `/etc/cron.d` are identical to 6.1.7.

### Live check

Read-only, on two production UCG-Fiber gateways. Both booted the build above at 15:04 UTC, and the deployed scripts are byte-identical to repo HEAD. `udm-boot` finished with status 0 on both. `ubnt-device-info model_short` returns `UCGF`. No hung task, workqueue lockup or other kernel warning this boot.

| Tweak | Gateway without SSD (10 + 15) | Gateway with SSD (08 + 09 + 15) |
|---|---|---|
| 08 PostgreSQL offload | N/A | ✓ At boot the SSD copy was authoritative; the script bound `/data/postgresql/14/apps/data` to `/dev/md3[/postgresql-14-apps]` and started cluster `14-apps` at 15:09:40 UTC. The running server is 14.25 |
| 09 PostgreSQL backup | N/A | ✓ At 15:09:44 UTC the script validated the cluster and both backup archives, and installed the helper and cron |
| 10 journald | ✓ `Storage=volatile`, `ForwardToSyslog=no`, 5.0M in `/run/log/journal` | N/A |
| 15 fan | ✓ The upgrade reset SDB `config.fan` to stock (100/68/109/103). Script 15 applied 65/55/85/90 at 15:05:43 UTC with no `ERROR`; `ufcd` restarted at 15:05:44, after the write. SDB holds the tuned values. `fan_ctrl_sm` maps = 4. Actuator inconclusive: the hottest sensor read 56.2 °C, below the 65 °C setpoint, so PWM held the 38 floor | ✓ The upgrade reset SDB `config.fan` to stock. Before script 15 ran, sensors at 67.9 to 80.6 °C held PWM at the 38 floor. Script 15 applied 65/55/85/90 at 15:09:51 UTC with no `ERROR`; `ufcd` restarted at 15:09:52. `fan_ctrl_sm` maps = 4. Actuator: PWM then rose 66 → 87 → 121 → 143 (5,461 rpm) with sensors at 67.9 to 78.3 °C |

### Network app and PostgreSQL 18

Not a firmware change, but seen live on the gateway with SSD. The Network app (`unifi-native` 11.1.65, installed at runtime, not part of the image) makes `unifi.service` want both `postgresql@14-apps` and `postgresql@18-apps`, and adds `skip-if-unconfigured.conf` drop-ins that run each `postgresql-cluster@<gen>-apps` unit only when `/etc/default/postgresql/<gen>-apps` exists. Its comment says a later `unifi-core` moves the apps cluster to PostgreSQL 18. On 6.1.11 only `14-apps` exists, so the 18 units are skipped (`postgresql@18-apps` logs a failed `AssertPathExists`, which `Wants=` ignores) and 08 is unaffected. Script 08 supports only `14-apps`. On a firmware without `/etc/default/postgresql/14-apps` it exits without changes, or stops with an error when the SSD copy is authoritative, so it fails closed. The first firmware that ships `18-apps` needs a compat check of the 14 → 18 migration against the SSD copy.

No new reference `.ko`: `qca-ssdk.ko` code is identical to `research/qca-ssdk-compare/qca-ssdk-6.0.15.ko`. Working files: `~/fw-6111-ucgf/` on the NAS.

## UCG-Max

| | |
|---|---|
| Build | `UCGMAX.ipq5322.v6.1.11.271b1ce.261209.1425` |
| `.bin` md5 | `9b5e86ec84dd9774b893eb2d330fa13d` (834,882,783 bytes) |
| Rootfs | zstd squashfs at offset `15784498`, 51,437 inodes |
| Kernel | `5.4.213-ui-ipq5322` |
| Baseline | UCG-Max 6.1.7 image. UCG-Fiber 6.1.11 image (same release) |

| Tweak | Static (UCG-Max image) |
|---|---|
| 19 + 20 SGMII+ | N/A. The modules are built for `5.4.213-ui-ipq9574` and do not load on the `ipq5322` kernel |
| 06 + 07 MongoDB | ✓ `mongod`, `mongodump`, `unifi-mongodb.service`, `/etc/default/unifi` identical to UCG-Max 6.1.7 and to UCG-Fiber 6.1.11 |
| 08 + 09 PostgreSQL | ✓ `/etc/default/postgresql/14-apps` (14 / apps / `/data/postgresql/14/apps` / 5434), `pg-cluster-setup`, `usr/lib/postgresql/14/`, `usr/share/postgresql-common/`, `/etc/postgresql*`, the units and both `14-apps` drop-ins identical to UCG-Max 6.1.7 and to UCG-Fiber 6.1.11. No `18-apps` definition |
| `mongodb-ssd-decommission.sh` | ✓ Its dependencies are covered by the 06 + 07 and 08 + 09 rows |
| 10 journald | ✓ `journald.conf` and the `syslog-ng/` tree identical to UCG-Max 6.1.7 and to UCG-Fiber 6.1.11 |
| 15 fan | ✓ `ufcd`, `uhwd`, `ufcd.service` and all 12 `statusdb` modules byte-identical to UCG-Fiber 6.1.11, where script 15 ran live on two gateways |

Every package common to the UCG-Max and UCG-Fiber 6.1.11 images has the same version. Against UCG-Max 6.1.7, 36 packages changed version, the same maintenance set as on the UCG-Fiber (`unifi-core` 6.1.43, `ustd` rebuild). The unit set (412) and `/etc/cron.d` are identical to UCG-Max 6.1.7. `ubnt-device-info` still carries `model_short`.

Working files: `~/fw-6111-ucgmax/` on the NAS.

## UXG-Fiber

| | |
|---|---|
| Build | `UXGA6AA.ipq9574.v6.1.11.271b1ce.261210.0213` |
| `.bin` md5 | `96ca4dabf9a207429775d5c6b5e3e876` (356,551,578 bytes) |
| Rootfs | zstd squashfs at offset `16065102`, 22,615 inodes |
| Kernel | `#5.4.213 SMP PREEMPT Thu Dec 10 02:26:15 CST 2026`, GCC 14.2.0-19 |
| vermagic | `5.4.213-ui-ipq9574 SMP preempt mod_unload aarch64`, unchanged. No module rebuild. |
| Baseline | UXG-Fiber 6.0.19 image (no UXG-Fiber 6.1.7 image was checked). UCG-Fiber 6.1.11 image (same release) for the kernel, modules and `ustd` |

| Tweak | Static (UXG-Fiber image) | Live (UXG-Fiber) |
|---|---|---|
| 19 + 20 SGMII+ | ✓ `qca-ssdk.ko` (`94454893…`) byte-identical to UCG-Fiber 6.1.11; against UXG-Fiber 6.0.19 only its strings changed. Kernel code identical to UCG-Fiber 6.1.11 (below), so the 6.1.7 `task_struct` analysis applies. Device tree: uniphy and SFP nodes unchanged from 6.0.19 | ✓ See below |
| 06 + 07 MongoDB | N/A. No `mongod`. The scripts exit at their model check | N/A |
| 08 + 09 PostgreSQL | N/A. No PostgreSQL `14-apps` cluster. The scripts exit at their model check | N/A |
| `mongodb-ssd-decommission.sh` | N/A, as 06 to 09 | N/A |
| 10 journald | ✓ `journald.conf` identical to 6.0.19. `syslog-ng/` identical except that `vpn_bonding_log.conf` is gone; script 10 finds routes by pattern, not by file name | ✓ See below |
| 15 fan | ✓ `ufcd.service` identical. `ustd` 6.0.11 → 6.1.1: `ufcd`, `uhwd` and all 12 `statusdb` modules byte-identical to UCG-Fiber 6.1.11, where script 15 ran live | ✓ See below |

This is the first UXG-Fiber image on the 6.1 kernel. The decompressed `Image` has the same size (13,398,024 bytes) and kallsyms set (36,178) as UCG-Fiber 6.1.11, differs from it in 96 bytes, and the per-function compare finds no changed function. The kernel changes from 6.0.x (hung task detector, workqueue watchdog, `task_struct` +16 bytes past the stack canary) are therefore the ones checked in [compat-6.1.7.md](compat-6.1.7.md): the SGMII+ module reads no shifted field.

Same 360-module set as 6.0.19. Against UCG-Fiber 6.1.11, 351 common modules are byte-identical; of the rest only `ubnthal.ko` differs in code (the UCG-Fiber build adds device-activation functions), and model detection works live. The device tree adds the EDMA loopback ring the UCG-Fiber has had since 6.0.10 and drops the four point-offload ring properties; SGMII+ does not use `qca-nss-dp`.

528 packages (531 in 6.0.19); 65 changed, added or removed: `ustd`, `ubnt-tools` 6.1.8, `udapi-server`, `unifi-hal`, Debian security updates (`libc6` deb13u6, `openssl` 3.5.10, `dbus` 1.16.6), and `ubntmdnsd`, `unifi-cloud-agent`, `unifi-ubntbox` and `bufferbloat-detector` removed. `python3`, `systemd`, `syslog-ng` and `nginx` did not change. Every package common to the UCG-Fiber 6.1.11 image has the same version except `node24`. The unit set (372) drops `stahtd`, `ubntconf` and `unifi-cloud-agent`; `udapi-bridge.service` moves its REST API to a socket. `/etc/cron.d` is identical to 6.0.19. `ubnt-device-info` still carries `model_short`.

### Live check

Read-only, on a production UXG-Fiber. It booted 6.1.11 at 15:47:02 UTC, and the running build and kernel banner match the image above. The deployed scripts 10 and 15 are byte-identical to repo HEAD, `udm-boot` finished with status 0, and `ubnt-device-info model_short` returns `UXG-FIBER`. No hung task, workqueue lockup or other kernel warning this boot.

| Tweak | Live (UXG-Fiber) |
|---|---|
| 20 SGMII+ (uniphy1, `eth6`) | ✓ Loaded at 15:48:47 UTC, 105 s after boot, by the gateway's SFP management script, in place of script 20. Module md5 `0a89feab…`, the repo artifact. Full dmesg sequence: symbols resolved, port bitmap `0x62` → `0x42`, forced 1G speed cleared, uniphy1 SGMII+ 2.5G, speed cache 1000 → 2500, speed reporting updated. `eth6` 2500Mb/s Full, uniphy1 clock 312.5 MHz, 0 rx or tx errors |
| 19 SGMII+ (uniphy2, `eth5`) | Not tested |
| 10 journald | ✓ `Storage=volatile`, `ForwardToSyslog=no`. 6.8M in `/run/log/journal`, 4K in `/var/log/journal`. 14 `conf.d` files have their local `log` statements commented out |
| 15 fan | ✓ The upgrade reset SDB `config.fan` to stock (100/109/103). Script 15 applied 65/85/90 at 15:47:48 UTC with no `ERROR`; `ufcd` restarted at 15:47:48, after the write. SDB holds the tuned values. `fan_ctrl_sm` maps = 4. Actuator inconclusive: the hottest sensor read 60.1 °C, below the 65 °C setpoint, so PWM held the 38 floor |
| 06 to 09 | N/A |

No new reference `.ko`: `qca-ssdk.ko` is byte-identical to the UCG-Fiber 6.1.11 one. Working files: `~/fw-6111-uxgf/` on the NAS.

## UXG-Max

| | |
|---|---|
| Build | `UXGB.ipq5322.v6.1.11.271b1ce.261210.0303` |
| `.bin` md5 | `171a5cd03b6f1b9b983f11a6df25e8a8` (344,203,326 bytes) |
| Rootfs | zstd squashfs at offset `15758138`, 22,087 inodes |
| Kernel | `5.4.213-ui-ipq5322` |
| Baseline | UXG-Max 6.0.19 image. UXG-Fiber 6.1.11 image (same release) |

| Tweak | Static (UXG-Max image) |
|---|---|
| 19 + 20 SGMII+ | N/A. The modules are built for `5.4.213-ui-ipq9574` and do not load on the `ipq5322` kernel |
| 06 to 09, `mongodb-ssd-decommission.sh` | N/A. No `mongod` and no PostgreSQL `14-apps` cluster. The scripts exit at their model check |
| 10 journald | ✓ `journald.conf` and `syslog-ng/` identical to UXG-Max 6.0.19 and to UXG-Fiber 6.1.11 |
| 15 fan | ✓ `ufcd`, `uhwd`, `ufcd.service` and all 12 `statusdb` modules byte-identical to UXG-Fiber 6.1.11, where script 15 ran live |

Every package common to the UXG-Max and UXG-Fiber 6.1.11 images has the same version. Against UXG-Max 6.0.19, 62 packages changed, the same maintenance set as on the UXG-Fiber (`ustd` 6.1.1, `ubnt-tools` 6.1.8). The unit set (369) drops `stahtd` and `ubntconf`; `/etc/cron.d` is identical to 6.0.19. `ubnt-device-info` still carries `model_short`. As in 6.0.19, no UXG-Max stock fan setpoints are on record.

Working files: `~/fw-6111-uxgmax/` on the NAS.
