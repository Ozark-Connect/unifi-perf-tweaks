# fan-control-tuning

**Script:** [`scripts/15-fan-control-tuning.sh`](../scripts/15-fan-control-tuning.sh)
**Compatibility:** Any UCG model with `uhwd`/`ufcd` + SDB fan control (UCG-Fiber, UCG-Max, others with PID-controlled fans), and the [UniFi Express 7](#unifi-express-7-ux7)
**Risk level:** Low - uses the official SDB API, non-persistent (resets when the fan daemon restarts)

## Problem

UniFi Cloud Gateways ship with extremely conservative fan controller setpoints. Typical defaults:

| Category | Default Setpoint | Problem |
|---|---|---|
| CPU | 100C | Fan barely runs; CPU idles at 68C+ |
| HDD | 68C | Marginal protection for NVMe/eMMC |
| rtl8372 | 109C | 10G switch chip gets no active cooling |
| rtl8261 | 103C | SFP+ PHY gets no active cooling |

With a low standby PWM (20), the fan frequently cycles fully off then back on.

### How This Differs From Other Fan Scripts

Most community fan control scripts run a background loop that continuously reads temperatures and writes PWM values. This creates:
- Constant eMMC writes from logging
- A process fighting `uhwd` for PWM control
- Unnecessary complexity

This script takes a different approach: it tunes the **existing** PID controller's setpoints via the official SDB API. One-shot at boot, no background process, no eMMC wear, no fighting with uhwd. The PID controller does what it was designed to do - just with better targets.

## Which daemon owns the fan loop

This changed in UniFi OS 6.0 and it is the single most important detail in this tweak.

| UniFi OS | Daemon running the PID loop | Notes |
|---|---|---|
| 5.1.x and earlier | `uhwd` | `ufcd` does not exist in the image at all |
| 6.0.x and later | **`ufcd`** ("UI fan control daemon") | `uhwd` no longer writes PWM |

On 6.0.x the fan loop lives in `ufcd.service`, which loads `ustd/hwmon/fan_ctrl_sm.so`. `uhwd` still runs and still reports thermal telemetry, but it never touches `pwm1`.

Writing `config.fan` to SDB never triggers a re-read on its own, so the **owning** daemon has to be restarted. Restarting the wrong one fails silently in a way that is easy to miss:

- The SDB write succeeds.
- Reading `config.fan` back shows the tuned setpoints.
- The script logs a clean `BEFORE`/`AFTER`.
- The fan keeps running on the **factory** setpoints it loaded at boot.

Confirmed on a UXG-Fiber running 6.0.5: with the CPU setpoint at 45 °C against a 58 °C CPU, the fan stayed pinned at its 15% floor (pwm 38) through a `uhwd` restart. Restarting `ufcd` instead ramped it immediately — pwm 38 → 82 → 127 → 195 → 204, and 1,927 → 7,021 rpm — then settled back to the floor once temperatures dropped below the tuned setpoints.

The script detects the owner at runtime with `systemctl cat ufcd.service`, so one script covers both generations.

## UniFi Express 7 (UX7)

| UniFi OS | Result |
|---|---|
| 6.2.7 | **Live** on two UX7s on 2026-12-30, one as the gateway and one in AP mode. Also bench tested |
| 5.2.17, 5.2.18 | Bench tested. The fan code is byte-identical between the two |

A bench test runs the image's own fan code against simulated sensors. A reboot with the script installed passed in AP mode. Not yet tested: a gateway-mode reboot, a UniFi OS upgrade with the script installed, and 5.2.x on real hardware.

The UX7 has two fan modes, and stock starts in the one that stops the fan:

| Mode | CPU below 85C | CPU 85-105C | CPU above 105C |
|---|---|---|---|
| `table` (stock default) | **0%, fan off** | 11% | 0% |
| `pid`, stock setpoints (CPU 97) | 11% | 11%, then ramps above 97C | Ramps |
| `pid`, this script (CPU 65) | 11%, ramps above 65C | Ramps | Ramps |

UniFi's `ustd-fan-switch.service` selects the mode from the CPU temperature: `table` at boot, `pid` at 85C, `table` again below 50C. Once a UX7 has reached 85C it rarely cools below 50C, so the fan then stays on.

The service saves its mode in `/tmp/ustd-switch-state`. If that file exists at start, the service restores the saved mode. If it is missing, it sets `table` mode. UniFi OS 6.2.7 mounts `/tmp` in RAM at boot, so the file is gone after every reboot. 5.2.17 and 5.2.18 do not enable that mount. The script itself is the same in 5.2.17 and 6.2.7.

The service's log, `/var/log/ustd/ustd_switch.log`, shows this across an upgrade from 5.2.17 to 6.2.7:

```
23:33:17 - CPU = 57.3 C (state: state_2), Fan RPM: 1603, PWM: 36
23:33:20 - Script terminated. Saving state: state_2
23:35:20 - Initialization: Setting fan to Table mode
23:35:21 - CPU = 54.7 C (state: state_1), Fan RPM: 0, PWM: 0
```

`state_1` is `table` mode. The other states are `pid`. The "Initialization" line appears only when the state file is missing. AP mode starts the same service from `mesh-mode.service`, so it is affected too.

A UX7 that levels off below 85C keeps its fan off. One that reaches 85C starts it: another UX7 owner reported 0 RPM after the 6.2.7 upgrade with the CPU in the low 80s, then a fan start without a change, at about 1,650-1,700 RPM.

That owner then lowered the 85C argument to 65 with a systemd override. By the service's code, the fan would still be off at each boot until the CPU reaches 65C, then run in `pid` mode at the stock setpoints. We have not tested this. This script starts the fan at boot and ramps it from 65C.

Setting only the PID setpoints does nothing in `table` mode, and setting `calc_type` alone lasts until that service writes it again.

On a UX7 (sysid `a69b`) the script:

1. Masks `ustd-fan-switch.service` with a runtime mask and stops it. The mask is in `/run`, so a reboot clears it.
2. Sets `calc_type` to `pid` and the CPU setpoint to 65 (stock 97).
3. Leaves `sensor-1`/`sensor-2` (95), `wifi-1`/`wifi-2` (97), and `standby` (11) at stock.

To revert without a reboot:

```bash
rm /data/on_boot.d/15-fan-control-tuning.sh
systemctl stop ustd-fan-switch.service
python3 << 'EOF'
import threading, time
from ustd.statusdb.sdb_client import SDBClient
c = SDBClient()
threading.Thread(target=c.run, daemon=True).start()
time.sleep(1)
fan = c.get("config.fan")
fan["PID"]["cpu"][0] = 97
fan["standby"] = 11
fan["calc_type"] = "table"
c.update("config.fan", fan)
time.sleep(1)
EOF
systemctl restart "$(systemctl cat ufcd.service >/dev/null 2>&1 && echo ufcd || echo uhwd)"
systemctl unmask --runtime ustd-fan-switch.service
rm -f /tmp/ustd-switch-state
systemctl start ustd-fan-switch.service
```

The fan then stops within about 3 minutes if the CPU is below 85C. That is stock behavior. Do not use the general [Reverting](#reverting) steps on a UX7: they write the UCG-Fiber setpoints.

The fan can take about 2 minutes to respond. UniFi's fan daemon waits 120 seconds after each start before it first sets the speed, and until then the fan holds its last speed.

### Measured results (6.2.7)

| | Fan | CPU | 5 GHz radio |
|---|---|---|---|
| Gateway, before the upgrade to 6.2.7 | 1,605 RPM | 57C | 65C |
| Gateway, stock 6.2.7, first 78 minutes after boot | 0 | 81C peak | 90C |
| Gateway, 12 minutes after the fan started | 1,609 RPM (peak 5,800) | 56C | 65C |
| AP mode, stock 6.2.7, 100 minutes after boot | 0 | 79C | 87C |
| AP mode, 7 minutes after the fan started | 1,750 RPM (peak 5,900) | 55C | 62C |
| AP mode, 5 minutes after a reboot with the script | 1,687 RPM | 54C | 63C |

The 11% minimum reads back as PWM 36 on a real UX7, not 28.

### AP mode

A UX7 adopted as an access point boots to `mesh-mode.target`, which conflicts with `multi-user.target`. `udm-boot` is enabled for `multi-user.target` only, so it does not run scripts in `/data/on_boot.d/` there. This is the same on 5.2.17, 5.2.18, and 6.2.7.

To run the script at boot in AP mode, start it from a oneshot unit with `WantedBy=mesh-mode.target multi-user.target` and `After=usdbd.service ufcd.service uhwd.service ustd-fan-switch.service`. NetworkOptimizer installs such a unit.

## What the Script Does

1. Detects whether `ufcd` or `uhwd` owns the fan loop
2. Waits for that daemon to become active (up to 2 minutes)
3. Connects to the Status Database (SDB) via Python
4. Reads the current `config.fan` PID configuration
5. Overwrites temperature setpoints with lower values
6. Restarts **the owning daemon** so the running PID loop picks up the changes
7. Logs before/after values plus a PWM/RPM snapshot, and exits

## Configuration

Edit the variables at the top of the script:

```sh
CPU_SETPOINT=65     # Default: 100
HDD_SETPOINT=55     # Default: 68
RTL8372_SETPOINT=85 # Default: 109
RTL8261_SETPOINT=90 # Default: 103
STANDBY=20          # Default: 20 (minimum PWM, left at stock)
```

### Before You Apply: Check Your Model

**PID category names vary by gateway model.** Before applying, check what categories your gateway has:

```bash
python3 -c "
import json, threading, time
from ustd.statusdb.sdb_client import SDBClient
c = SDBClient()
t = threading.Thread(target=c.run, daemon=True); t.start(); time.sleep(1)
fan = c.get('config.fan')
print(json.dumps(fan, indent=2))
"
```

If your gateway has different category names than `cpu`, `hdd`, `rtl8372`, `rtl8261`, update the script accordingly. The script only modifies categories that exist - missing categories are safely skipped.

## PID Controller Background

The fan daemon uses a PID (Proportional-Integral-Derivative) algorithm per temperature category. Each category is an array of 11 values:

| Index | Field | Description |
|---|---|---|
| 0 | **Setpoint** | Target temperature (C) - **this is what we tune** |
| 1 | Kp | Proportional gain (-1.0) |
| 2 | Ki | Integral gain (-0.1) |
| 3 | Kd | Derivative gain (0.0) |
| 4 | auto_mode | Hardware autonomous mode |
| 5 | fan_id | Physical fan (1 or 2) |
| 6 | min_output | Minimum fan speed (0-100) |
| 7 | max_output | Maximum fan speed (0-100) |
| 8 | initial_output | Starting output |
| 9 | weight | Category priority |
| 10 | enabled | Active flag |

With negative Kp and a high setpoint, the PID output stays at minimum until temperatures approach the setpoint. Lowering the setpoint makes the PID respond at lower temperatures - the fan engages earlier and keeps components cooler.

We only change index 0 (setpoint). `standby` is written back at its stock value of 20, since its exact role is not fully established. All other PID parameters remain at factory defaults.

The factory defaults themselves live in `ustd/tools/uhardware_fan.py` as `FAN_CONFIG_MAPPING`, keyed by sysid (`a6aa` = UXG-Fiber, `a6a8` = UCG-Fiber). Read your model's stock table without guessing:

```bash
python3 -c "
import json
import ustd.tools.uhardware_fan as uf
sysid = uf.load_sysid(True)
print(sysid, json.dumps(uf.FAN_CONFIG_MAPPING[sysid], indent=2))
"
```

## Verification

```bash
# Check current fan speed
cat /sys/class/hwmon/hwmon0/pwm1        # PWM (0-255)
cat /sys/class/hwmon/hwmon0/fan1_input   # RPM

# Check script log
cat /var/log/fan-control-tuning.log

# Re-check config.fan (use the python command above)
```

**Reading `config.fan` back is not proof the setpoints are in effect.** It only proves the SDB write landed. SDB retains whatever was written whether or not any daemon consumed it.

To confirm the loop is actually live, check that the fan daemon has the state machine loaded:

```bash
# 6.0.x
sudo grep -c fan_ctrl_sm /proc/$(pgrep -x ufcd)/maps    # expect 4, not 0
# 5.1.x
sudo grep -c fan_ctrl_sm /proc/$(pgrep -x uhwd)/maps
```

The honest functional test is to temporarily set a setpoint below a component's current temperature, restart the owning daemon, and watch `pwm1` climb. Put the setpoint back afterwards.

A low PWM on its own is **not** a failure. When every component sits below its setpoint the PID correctly parks the fan at its floor (`min_output` 15% = pwm 38 on UCG/UXG-Fiber). Judge the result against the temperatures, not against the PWM alone.

### Measured Results (UCG-Fiber)

| PWM | RPM | Thermal Impact |
|---|---|---|
| 0 (off) | 0 | Passive equilibrium ~68C |
| 89 (35%) | ~3,810 | Steady state ~52-55C |
| 128 (50%) | ~5,067 | Steady state ~53-58C |
| 255 (100%) | ~7,927 | Maximum cooling |

## Reverting

Remove the boot script and reboot - the fan daemon re-initializes `config.fan` to stock defaults during a full boot:

```bash
rm /data/on_boot.d/15-fan-control-tuning.sh
reboot
```

**Note:** restarting the fan daemon alone does **not** clear tuned values from the SDB. The SDB retains PID setpoints across daemon restarts. To revert without rebooting, write stock defaults back to the SDB explicitly:

```bash
python3 << 'EOF'
import threading, time
from ustd.statusdb.sdb_client import SDBClient
c = SDBClient()
t = threading.Thread(target=c.run, daemon=True)
t.start()
time.sleep(1)
fan = c.get("config.fan")
pid = fan.get("PID", {})
stock = {"cpu": 100, "hdd": 68, "rtl8372": 109, "rtl8261": 103}
for k, v in stock.items():
    if k in pid:
        pid[k][0] = v
fan["standby"] = 20
c.update("config.fan", fan)
time.sleep(1)
EOF
systemctl restart "$(systemctl cat ufcd.service >/dev/null 2>&1 && echo ufcd || echo uhwd)"
```

*Updated May 2026: previous versions stated `systemctl restart uhwd` was sufficient to revert. Testing on firmware 5.0.16 confirmed the SDB retains tuned values across uhwd restarts. A full reboot or explicit SDB reset is required.*
