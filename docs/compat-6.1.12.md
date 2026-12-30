# UniFi OS 6.1.12 Compatibility Verification

**Result: compatible on UCG-Fiber and UCG-Max.** Static checks of each model's own image, and a read-only live check on a production UCG-Fiber with SSD (08 + 09 + 15), on 2026-12-18. Baseline: the 6.1.11 image of the same model.

6.1.12 is a fast follow to 6.1.11. Its release notes list the Identity Sync Service 1.8.12, "Improved device stability", and an Identity Firewall fix for One-Click VPN clients. The image matches: the identity stack moved, the kernel changed in two IPv6 tunnel functions, and every tweak dependency is unchanged. The 6.1.11 kernel fix (CVE-2026-139281 in the 6.1.11 release notes) is still in place: the kernel functions 6.1.11 changed, `nf_ct_frag6_gather` included, are code-identical to 6.1.11, and all 362 UCG-Fiber modules, `nf_nat.ko` included, are byte-identical to 6.1.11.

- [UCG-Fiber](#ucg-fiber)
- [UCG-Max](#ucg-max)

## UCG-Fiber

| | |
|---|---|
| Build | `UCGF.ipq9574.v6.1.12.8afe4c5.261217.2156` |
| `.bin` md5 | `a080300933d5206c14cacad7a6baa017` (949,827,311 bytes) |
| Rootfs | zstd squashfs at offset `16177170`, 52,410 inodes |
| Kernel | `#5.4.213 SMP PREEMPT Thu Dec 17 22:06:13 CST 2026` (rebuilt, two functions changed), GCC 14.2.0-19 |
| vermagic | `5.4.213-ui-ipq9574 SMP preempt mod_unload aarch64`, unchanged. No module rebuild. |
| Baseline | 6.1.11 UCG-Fiber image |

| Tweak | Static (UCG-Fiber image) |
|---|---|
| 19 + 20 SGMII+ | ✓ All 362 modules byte-identical to 6.1.11, `qca-ssdk.ko` (`94454893…`) included. Both device trees byte-identical; default configuration still `ucgfiber-2`. Kernel symbol set identical (36,178), and no function the module uses changed |
| 06 + 07 MongoDB | ✓ `mongod`, `mongodump`, `unifi-mongodb.service`, `/etc/default/unifi` identical to 6.1.11 |
| 08 + 09 PostgreSQL | ✓ `/etc/default/postgresql/14-apps` (14 / apps / `/data/postgresql/14/apps` / 5434), `pg-cluster-setup`, `usr/lib/postgresql/14/`, `usr/share/postgresql-common/`, `/etc/postgresql*`, the units and both `14-apps` drop-ins identical to 6.1.11. No `18-apps` definition |
| `mongodb-ssd-decommission.sh` | ✓ Its dependencies are covered by the 06 + 07 and 08 + 09 rows |
| 10 journald | ✓ `journald.conf` and the `syslog-ng/` tree identical to 6.1.11 |
| 15 fan | ✓ `ufcd.service` identical. `ustd` rebuilt (still 6.1.1): `ufcd`, `uhwd` and all 12 `statusdb` modules, `sdb_client.so` included, `.text`-identical to 6.1.11, where script 15 ran live on two gateways |

### Kernel

The decompressed `Image` keeps its size (13,398,024 bytes) and its kallsyms set (36,178 entries). The per-function compare finds two code changes, both in the IPv6 tunnel driver's ICMP error handlers:

| Function | Change |
|---|---|
| `ip4ip6_err` | 960 → 1,004 bytes. Zeroes the skb control block, and rejects an inner packet whose first nibble is not 4 or whose IHL is below 5 before it builds the IPv4 ICMP error |
| `ip6ip6_err` | 388 → 408 bytes. Zeroes the skb control block before the error is passed on |

Their growth shifts the code after them, which accounts for the 615,877 differing `Image` bytes. Neither touches phylib, the SerDes, workqueues or the structures the SGMII+ module reads. `nf_ct_frag6_gather` and `psci_sys_poweroff`, the two functions 6.1.11 changed, are code-identical to 6.1.11.

### Userland

581 packages, as in 6.1.11. 13 changed version: the identity stack (`ucs-agent` and `unifi-credential-server` 1.8.12, `unifi-directory` 2.7.11, `unifi-face-shared-lib`, `ulp-go`), `uos-agent` 6.1.16, `analytic-report-go`, the `ustd` rebuild, and Debian security updates (Samba libraries `libtalloc2`/`libtdb1`/`libwbclient0` deb13u3, `passwd`/`login.defs` 4.17.5). `postgresql-14`, `mongod`, `python3`, `systemd`, `syslog-ng` and `nginx` did not change. The unit set (416) is unchanged; only `ucs-agent.service` changed (adds `RestartPreventExitStatus = 78`). `/etc/cron.d` is identical to 6.1.11.

### Live check

Read-only, on a production UCG-Fiber with SSD (08 + 09 + 15; 10 and SGMII+ not deployed there). It booted the build above at 10:31:23 UTC on 2026-12-18; the running build and kernel banner match the image. The deployed scripts are byte-identical to repo HEAD, `udm-boot` finished with status 0, and `ubnt-device-info model_short` returns `UCGF`. No hung task, workqueue lockup or other kernel warning this boot.

| Tweak | Live (UCG-Fiber with SSD) |
|---|---|
| 08 PostgreSQL offload | ✓ The SSD copy was authoritative; the script bound `/data/postgresql/14/apps/data` to `/dev/md3[/postgresql-14-apps]`, started cluster `14-apps` (14.25) and restarted `unifi.service` at 10:36:40 UTC, then installed `unifi-pg-ssd-sync.service` (active) |
| 09 PostgreSQL backup | ✓ At 10:36:47 UTC the script validated the cluster and both backup archives, and installed the helper and cron |
| 15 fan | ✓ The upgrade reset the setpoints to stock (100/68/109/103). Script 15 applied 65/55/85/90 at 10:36:55 UTC with no `ERROR`; `ufcd` restarted at 10:36:56, after the write. `fan_ctrl_sm` maps = 4. PWM 55 after the restart, above the 38 floor |

No new reference `.ko`. Working files: `~/fw-6112-ucgf/` on the NAS.

## UCG-Max

| | |
|---|---|
| Build | `UCGMAX.ipq5322.v6.1.12.8afe4c5.261217.2153` |
| `.bin` md5 | `b94c042e56643c947b14195f24114f22` (835,112,612 bytes) |
| Rootfs | zstd squashfs at offset `15784950`, 51,436 inodes |
| Kernel | `5.4.213-ui-ipq5322` |
| Baseline | UCG-Max 6.1.11 image. UCG-Fiber 6.1.12 image (same release) |

| Tweak | Static (UCG-Max image) |
|---|---|
| 19 + 20 SGMII+ | N/A. The modules are built for `5.4.213-ui-ipq9574` and do not load on the `ipq5322` kernel |
| 06 + 07 MongoDB | ✓ `mongod`, `mongodump`, `unifi-mongodb.service`, `/etc/default/unifi` identical to UCG-Max 6.1.11 and to UCG-Fiber 6.1.12 |
| 08 + 09 PostgreSQL | ✓ `/etc/default/postgresql/14-apps` (14 / apps / `/data/postgresql/14/apps` / 5434), `pg-cluster-setup`, `usr/lib/postgresql/14/`, `usr/share/postgresql-common/`, `/etc/postgresql*`, the units and both `14-apps` drop-ins identical to UCG-Max 6.1.11 and to UCG-Fiber 6.1.12. No `18-apps` definition |
| `mongodb-ssd-decommission.sh` | ✓ Its dependencies are covered by the 06 + 07 and 08 + 09 rows |
| 10 journald | ✓ `journald.conf` and the `syslog-ng/` tree identical to UCG-Max 6.1.11 and to UCG-Fiber 6.1.12 |
| 15 fan | ✓ `ufcd`, `uhwd`, `ufcd.service` and all 12 `statusdb` modules byte-identical to UCG-Fiber 6.1.12 |

Of 346 modules, 337 are byte-identical to UCG-Max 6.1.11. Eight differ only in strings. `qca-nss-dp.ko` changed code: `edma_tx_ring_xmit` grows from 1,292 to 1,380 bytes and now calls `__skb_pad`, so the EDMA transmit path pads short frames. The package set is the UCG-Fiber one plus `qca-nss-dp-ipq5322`: 12 changed against UCG-Max 6.1.11, and every package common to the UCG-Fiber 6.1.12 image has the same version. The unit set (412) and `/etc/cron.d` are identical to UCG-Max 6.1.11. `ubnt-device-info` still carries `model_short`. The kernel `Image` was not compared.

Working files: `~/fw-6112-ucgmax/` on the NAS.
