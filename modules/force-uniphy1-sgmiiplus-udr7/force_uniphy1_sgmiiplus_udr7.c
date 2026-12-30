/* UDR7 (IPQ5322) eth4 SFP+ cage: SSDK port 2 on uniphy1, single SFP port.
 * Default mode tested on UniFi OS UDR7 6.1.7; hold=1 is untested on this board.
 * SGMII_SET_MUX: this SSDK needs the port MAC mux moved to XGMAC for SGMII+.
 * DT_SFP_NODE: refuse to load unless the DT says port 2 is the SFP cage.
 */
#define UNIPHY_INDEX 1
#define SSDK_PORT_ID 2
#define SSDK_MIN_PORT 2
#define SSDK_MAX_PORT 2
#define SGMII_IFACE "eth4"
#define SGMII_BOARD "UDR7"
#define SGMII_LOG_PREFIX "force_sgmiiplus_udr7"
#define DT_MACHINE_COMPAT "qcom,ipq5332"
#define SGMII_SET_MUX
#define DT_SFP_NODE "/soc/ess-instance/ess-switch@3a000000/qcom,port_phyinfo/port@1"
#include "sfp_sgmiiplus.h"
