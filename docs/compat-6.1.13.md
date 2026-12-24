# UniFi OS 6.1.13 Compatibility Verification

**Result: compatible on UXG-Fiber and UXG-Max.** Static checks of each model's own image, on 2026-12-23. No live check yet. Baseline: the 6.1.11 image of the same model.

The kernel changes in two IPv6 tunnel functions, the same change the UCG-Fiber got in 6.1.12. Every tweak dependency is unchanged in code.

- [UXG-Fiber](#uxg-fiber)
- [UXG-Max](#uxg-max)

## UXG-Fiber

| | |
|---|---|
| Build | `UXGA6AA.ipq9574.v6.1.13.750176a.261221.1148` |
| `.bin` md5 | `599e28755a2b039647f72ed94b2f5619` (356,662,951 bytes) |
| Rootfs | zstd squashfs at offset `16065894`, 22,619 inodes |
| Kernel | `#5.4.213 SMP PREEMPT Mon Dec 21 11:50:17 CST 2026` (rebuilt, two functions changed), GCC 14.2.0-19 |
| vermagic | `5.4.213-ui-ipq9574 SMP preempt mod_unload aarch64`, unchanged. No module rebuild. |
| Baseline | 6.1.11 UXG-Fiber image. UCG-Fiber 6.1.12 image for the kernel and `ustd` |

| Tweak | Static (UXG-Fiber image) |
|---|---|
| 19 + 20 SGMII+ | ✓ All 360 modules byte-identical to 6.1.11, `qca-ssdk.ko` (`94454893…`) included; the SGMII+ module ran live on that build. Device tree byte-identical. Kernel symbol set identical (36,178), and no function the module uses changed |
| 06 to 09, `mongodb-ssd-decommission.sh` | N/A. No `mongod` and no PostgreSQL `14-apps` cluster. The scripts exit at their model check |
| 10 journald | ✓ `journald.conf` and the `syslog-ng/` tree identical to 6.1.11 |
| 15 fan | ✓ `ufcd.service` identical. `ustd` rebuilt (still 6.1.1): `ufcd`, `uhwd` and all 12 `statusdb` modules, `sdb_client.so` included, `.text`-identical to 6.1.11 and byte-identical to UCG-Fiber 6.1.12, where script 15 ran live |

### Kernel

The decompressed `Image` keeps its size (13,398,024 bytes). The per-function compare finds two code changes against 6.1.11: `ip4ip6_err` (960 → 1,004 bytes) and `ip6ip6_err` (388 → 408 bytes), the IPv6 tunnel ICMP error handlers. Against UCG-Fiber 6.1.12 no function differs (55 differing bytes in the whole `Image`), so the analysis in [compat-6.1.12.md](compat-6.1.12.md#kernel) applies: neither function touches phylib, the SerDes, workqueues or the structures the SGMII+ module reads.

### Userland

528 packages, as in 6.1.11. 16 changed version: `ustd`, `mcagent`, `libubnt`, `dpi-util`, `analytic-report-go`, the base-files packages, `node24` 24.24.0, and Debian updates (`dropbear-bin` deb13u2, `libtomcrypt1`, Samba libraries deb13u3, `passwd`/`login.defs` 4.17.5). `python3`, `systemd`, `syslog-ng` and `nginx` did not change. The unit set (372), `/etc/systemd` and `/etc/cron.d` are identical to 6.1.11. `ubnt-device-info` is byte-identical.

New firmware boot logic, none of which touches `/data/on_boot.d` or a tweak:

- `uxgpro-setup.service` gets a start condition: it is skipped when the Network service is enabled and its BLE transport is off.
- `61-restore-uxg-setup-monitor` puts back the `uxg_setup_monitor` cron file when it is missing and `uxgpro-setup` is enabled.
- `90-clean-orphaned-s3.sh` deletes support-report bundles (`*.s3.gz`) over a day old from the `aws_s3` folders when their report is gone.

No new reference `.ko`. Working files: `~/fw-6113-uxgf/` on the NAS.

## UXG-Max

| | |
|---|---|
| Build | `UXGB.ipq5322.v6.1.13.750176a.261221.1148` |
| `.bin` md5 | `e3756b05f4b8a60b548c061cb57bb8cd` (344,320,087 bytes) |
| Rootfs | zstd squashfs at offset `15756126`, 22,091 inodes |
| Kernel | `5.4.213-ui-ipq5322` |
| Baseline | 6.1.11 UXG-Max image. UXG-Fiber 6.1.13 image (same release) |

| Tweak | Static (UXG-Max image) |
|---|---|
| 19 + 20 SGMII+ | N/A. The modules are built for `5.4.213-ui-ipq9574` and do not load on the `ipq5322` kernel |
| 06 to 09, `mongodb-ssd-decommission.sh` | N/A. No `mongod` and no PostgreSQL `14-apps` cluster. The scripts exit at their model check |
| 10 journald | ✓ `journald.conf` and the `syslog-ng/` tree identical to 6.1.11 |
| 15 fan | ✓ `ufcd`, `uhwd`, `ufcd.service` and all 12 `statusdb` modules byte-identical to UXG-Fiber 6.1.13, and `.text`-identical to UXG-Max 6.1.11 |

The kernel has the same two function changes as the UXG-Fiber (34,143 symbols, set identical), and all three device trees are byte-identical. Of 344 modules, 335 are byte-identical to 6.1.11 and eight differ only in strings. `qca-nss-dp.ko` changed code: `edma_tx_ring_xmit` grows from 1,292 to 1,380 bytes and now calls `__skb_pad`, so the EDMA transmit path pads short frames. It is code-identical to UCG-Max 6.1.12.

17 packages changed: the UXG-Fiber set plus `qca-nss-dp-ipq5322`. Every package common to the UXG-Fiber 6.1.13 image has the same version. The unit set (369), `/etc/systemd` and `/etc/cron.d` are identical to 6.1.11, and the new boot logic is the same as on the UXG-Fiber. As in 6.1.11, no UXG-Max stock fan setpoints are on record.

Working files: `~/fw-6113-uxgmax/` on the NAS.
