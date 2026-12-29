# UniFi OS 6.2.7 Compatibility Verification

**Result: compatible on UCG-Fiber and UCG-Max.** Static check of each model's own image on 2026-12-29. No live check. Baseline: the 6.2.6 image of the same model.

A gateway that comes from 6.1.x or earlier moves to PostgreSQL 18 on this upgrade, the same as on 6.2.6. If it runs 08, [update 08 first](postgresql-ssd-offload.md#upgraded-to-626-with-an-older-08).

| | UCG-Fiber | UCG-Max |
|---|---|---|
| Build | `UCGF.ipq9574.v6.2.7.52992db.261229.1727` | `UCGMAX.ipq5322.v6.2.7.52992db.261229.1727` |
| `.bin` md5 | `ad77872a1f3aaf7800ddb27bd42d8bce` (963,677,887 bytes) | `d0d3c7128e973e4ea98e54f6741867fc` (847,502,883 bytes) |
| Rootfs offset | `16175926` | `15777038` |
| vermagic | `5.4.213-ui-ipq9574 SMP preempt mod_unload aarch64`, unchanged | `5.4.213-ui-ipq5322 SMP preempt mod_unload aarch64`, unchanged |

| Tweak | UCG-Fiber | UCG-Max |
|---|---|---|
| 19 + 20 SGMII+ | ✓ `qca-ssdk.ko` byte-identical to 6.2.6 (`f325544b…`). Both device trees byte-identical | N/A (`ipq5322` kernel) |
| 06 + 07 MongoDB | ✓ `mongod`, `mongodump`, `unifi-mongodb.service`, `/etc/default/unifi` identical | ✓ Same |
| 08 + 09 PostgreSQL | ✓ `18-apps`, `pg-cluster-upgrade`, `pg-cluster-setup`, the PostgreSQL 14 and 18 binaries, and every unit identical, so the 6.2.6 rehearsal and live result apply | ✓ Same files, static only on this model |
| `mongodb-ssd-decommission.sh` | ✓ Dependencies unchanged | ✓ Same |
| 10 journald | ✓ `journald.conf` and `syslog-ng/` identical | ✓ Same |
| 15 fan | ✓ `ufcd`, `uhwd`, `ufcd.service` and all of `ustd` identical | ✓ Same |

## What changed

A diff of the complete root filesystem gives 37 changed paths on each model. Two packages changed version:

| Package | 6.2.6 | 6.2.7 |
|---|---|---|
| `sudo` | 1.9.16p2-3+deb13u2 | 1.9.16p2-3+deb13u9 |
| `ulp-go` | 1.16.7+45 | 1.16.8+48 |

`pam_usermapper.so` also changed, with the same package version. The rest is build output (version stamps, dpkg state, generated certificates and host IDs). No tweak uses `sudo`, `ulp-go` or `pam_usermapper.so`.

- **Kernel:** rebuilt 2026-12-29 with no code change. 56 bytes differ on the UCG-Fiber and 53 on the UCG-Max: build timestamps, build-id, initramfs file times.
- **Modules:** all 363 (UCG-Fiber) and 347 (UCG-Max) are byte-identical to 6.2.6.
- **Units and `/etc/cron.d`:** identical.

Working files: `~/fw-627-ucgf/`, `~/fw-627-ucgmax/`, scripts `~/tools-627/` on the NAS (`full.sh` is the complete root filesystem diff).
