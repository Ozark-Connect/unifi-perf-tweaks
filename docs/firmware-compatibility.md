# UniFi OS Compatibility History

Newest first. Each version links to its full result.

- **Live:** the listed tweaks ran on a real gateway on that version. The other tweaks that model supports were checked statically.
- **Static:** checked against that model's own firmware image, not run on a gateway.
- **-**: not checked on that model. It does not mean incompatible.

| UniFi OS | UCG-Fiber | UCG-Max | UXG-Fiber | UXG-Max | Notes |
|---|---|---|---|---|---|
| [6.2.7](compat-6.2.7.md) | Static | Static | - | - | From 6.1.x or earlier, this upgrade also moves to PostgreSQL 18: **update `08` first** |
| [6.2.6](compat-6.2.6.md) | Live: 08, 09, 15 | Static | - | - | First release with PostgreSQL 18. **Update `08` before you upgrade to it** |
| [6.1.13](compat-6.1.13.md) | - | - | Static | Static | |
| [6.1.12](compat-6.1.12.md) | Live: 08, 09, 15 | Static | - | - | |
| [6.1.11](compat-6.1.11.md) | Live: 08, 09, 10, 15 | Static | Live: SGMII+, 10, 15 | Static | |
| [6.1.7](compat-6.1.7.md) | Live: 08, 09, 10, 15 | Static | - | - | First 6.1.x kernel |
| [6.0.19](compat-6.0.19.md) | Live: 08, 09, 15 | - | Live: SGMII+, 10, 15 | Static | |
| [6.0.17](compat-6.0.17.md) | Static | - | Live: SGMII+, 10, 15 | Static | |
| [6.0.16](compat-6.0.16.md) | Static | - | - | - | |
| [6.0.15](compat-6.0.15.md) | Live: 08, 09, 15 | - | - | - | |
| [6.0.13](compat-6.0.13.md) | Static | - | - | - | |
| [6.0.12](compat-6.0.12.md) | Live: 08, 09, 10, 15 | - | - | - | First check of `08` and `09` |
| [6.0.11](compat-6.0.11.md) | Static | - | - | - | |
| [6.0.10](compat-6.0.10.md) | Static | - | Live: SGMII+, 10, 15 | - | |
| [6.0.9](compat-6.0.9.md) | Live: 06, 07, 10, 15 | - | - | - | |
| [6.0.7](compat-6.0.7.md) | Static | - | - | - | |
| [6.0.5](compat-6.0.5.md) | - | - | Live: SGMII+, 10, 15 | - | Debian 13 userland |
| [5.1.31](compat-5.1.31.md) | Static | - | - | - | |
| [5.1.30](compat-5.1.30.md) | Static | - | - | - | |
| [5.1.29](compat-5.1.29.md) | Static | - | - | - | |
| [5.1.28](compat-5.1.28.md) | Live: SGMII+, 06, 07, 10, 15 | - | - | - | |
| [5.1.26](compat-5.1.26.md) | Live: 06, 07, 10, 15 | - | Live: SGMII+, 10, 15 | - | |
| [5.1.21](compat-5.1.21.md) | Live: SGMII+, 06, 07, 10, 15 | - | - | - | |
| [5.1.19](compat-5.1.19.md) | Live: SGMII+ | - | - | - | |

SGMII+ is `19` / `20`, for the UCG-Fiber and UXG-Fiber only. `06` to `09` need an SSD, so they do not apply to the UXG line. Which database pair applies depends on the Network app: `06` / `07` for MongoDB, `08` / `09` for PostgreSQL (UniFi Network 11.0.81 and later).

Older versions, UCG-Fiber: 5.0.16 and 5.1.7 (`06` and `07`, through the upgrade between them), 5.1.11 (user-tested), and [5.1.15](compat-5.1.15.md).
