# sfp-sgmiiplus on the UDR7

**Script:** [`scripts/20-sfp-sgmiiplus-udr7.sh`](../scripts/20-sfp-sgmiiplus-udr7.sh) (eth4, the UDR7 SFP+ port)
**Module:** [`modules/force-uniphy1-sgmiiplus-udr7/`](../modules/force-uniphy1-sgmiiplus-udr7/)
**Compatibility:** UniFi Dream Router 7 (IPQ5322), UniFi OS UDR7 6.1.7, kernel `5.4.213-ui-ipq5322-wireless`
**Status:** Testing. Default mode (`hold=0`) runs on one UDR7 with a Huawei MA5671A; `hold=1` is untested on hardware.

Tested setup:

| | |
|---|---|
| Router | UDR7, `boardrevision=16`, firmware `UDR7.ipq5322.v6.1.7.2e6c319.261125.1938` |
| DT | model `Qualcomm Technologies, Inc. IPQ5332/AP-MI01.6`, compatible `qcom,ipq5332-ap-mi01.6 qcom,ipq5332` |
| `qca-ssdk.ko` | sha256 `3287fe429b1a3f747670288c93ffb35a71d3d7f3e22754530b2a7d53e2dc5503` |
| `qca-nss-dp.ko` | sha256 `ca1494ef8840514639bcdf401b7c481898caca5ca5899efadcb889e196d6e359` |
| Tested module binary | sha256 `ccb736186ce8a6010072c88987ff25ab33781936a66c818c07553630038c8ddc` (this source with `SGMIIPLUS_VERSION "5-udr7.2"`) |
| SFP | Huawei MA5671A, firmware `OpenWrt SFP 7.5.3 14.07_ltq`, `sgmii_mode 5` (2.5G HSGMII); GPON, PPPoE on a VLAN |

Same shared implementation as the UCG-Fiber / UXG-Fiber modules, with three board options
set by the wrapper:

| Option | UDR7 value | Why |
|---|---|---|
| `SSDK_PORT_ID`, `SSDK_MIN_PORT`/`SSDK_MAX_PORT` | 2 / 2-2 | The SFP+ cage (`eth4`, `3a504000.dp1`) is SSDK port 2 on uniphy1, the only SFP port |
| `SGMII_SET_MUX` | on | See below |
| `DT_SFP_NODE`, `DT_MACHINE_COMPAT` | `.../qcom,port_phyinfo/port@1`, `qcom,ipq5332` | Refuses to load unless the DT says port 2 is `media-type = "sfp"`; other IPQ5332 boards share the kernel release |

Without these defines the header compiles exactly as before for the UCG-Fiber / UXG-Fiber.

## MAC mux (`SGMII_SET_MUX`)

On the UDR7 the uniphy mode change alone gave a 2.5G SerDes link (`pcs_link=1`, register
`0x07A10218` = 0x50, 312.5 MHz, ethtool 2500/full) but no traffic: MAC `tx_frame` stayed
frozen and nss-dp `tx_dropped` kept climbing. `rmmod` restored the uniphy mode but not
traffic; it needed a reboot.

The port MAC type (`qca_hppe_port_mac_type_get`) was still 1 (GMAC). Stock
`_adpt_hppe_port_interface_mode_apply` calls `adpt_hppe_port_mux_mac_type_set(dev, port,
mode0, mode1, mode2)` right after the uniphy mode set. That picks XGMAC (2) for 0x0c
unless port feature 4 is set, and GMAC (1) for 0x14. With `SGMII_SET_MUX` the module
calls it after updating mac_mode on load, and again after restoring it on unload:

```
force_sgmiiplus_udr7: sgmii+: port 2 mac type 1 -> 2 (ret 0)
force_sgmiiplus_udr7: revert: port 2 mac type 2 -> 1 (ret 0)
```

With the mux set, traffic flows at 2.5G, and `rmmod` returns the port to a working 1G
link in about 6 s.

## Loader

`20-sfp-sgmiiplus-udr7.sh` is main's `20-sfp-sgmiiplus.sh` for `eth4` and
`force_uniphy1_sgmiiplus_udr7`, with the same clock retries, 45 s clock hold, optional
hold mode, recovery budget and pppd hangup. It runs from `/data/on_boot.d/`; the UDR7
does not ship udm-boot, so install it as in [prerequisites](prerequisites.md). Two
additions:

- **Board check.** No module action unless `/proc/ubnthal/system.info` has
  `systemid=a67a`. The module checks the device tree on its own as well.
- **Transmit path.** A 312.5 MHz clock alone does not prove a data path on this board
  (see the mux section). `ethtool -S eth4` `tx_dropped` is read when the clock hold
  starts and when it ends. If it grew by more than 10, the attempt fails, the module
  is removed and the normal retry continues. In hold mode the watcher checks it
  every 5 s too. On a working port it stays at 0. With the port stuck on GMAC it
  counts every frame, while the MAC's `tx_frame` stands still.

## Offsets

Read from the UDR7's own `qca-ssdk.ko` / `qca-nss-dp.ko` (6.1.7); all match the
UCG-Fiber: cfg mutex `+0x990`, MAC sync work `+0x9b0`, MIB work `+0x2a0`,
link/speed/duplex caches `+0x650`/`+0x690`/`+0x6d0`; `phy_device` `mdio.addr` 0x318,
`drv` 0x338, `speed` 0x378, `duplex` 0x37c, `advertising` 0x398, `lock` 0x430;
`phy_driver` `name` 0x98, `config_aneg` 0xf0.

The firmware has no `MODVERSIONS` and no `MODULE_SIG`. It uses `CONFIG_MODULE_STRIPPED=y`,
and `KALLSYMS_ALL` is off. The vermagic is
`5.4.213-ui-ipq5322-wireless SMP preempt mod_unload aarch64`.

## Building

```bash
ssh root@<udr7> 'zcat /proc/config.gz' > /path/to/build/config
docker run --rm -v "$PWD":/repo:ro -v /path/to/build:/out \
  debian@sha256:4c25275446ca371766b8b093c696782eabce06263fccacb8d5d813b3dc44b308 \
  bash /repo/modules/force-uniphy1-sgmiiplus-udr7/build.sh /out/config
```

The same QSDK commit applies; the `udr7` target sets `LOCALVERSION` to
`-ui-ipq5322-wireless` and checks that vermagic.
