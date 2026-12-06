# sfp-sgmiiplus on the UDR7

**Module:** [`modules/force-uniphy1-sgmiiplus-udr7/`](../modules/force-uniphy1-sgmiiplus-udr7/)
**Compatibility:** UniFi Dream Router 7 (IPQ5322), UniFi OS UDR7 6.1.7, kernel `5.4.213-ui-ipq5322-wireless`
**Status:** Testing. Default mode (`hold=0`) runs on one UDR7 with a Huawei MA5671A; `hold=1` is untested.
**Loader:** not in this repo. A systemd loader/watchdog for the UDR7 is at
[MeGunes/udr7-sfp-2.5g](https://github.com/MeGunes/udr7-sfp-2.5g).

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
