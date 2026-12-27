"""Run the production Telink callback on a host, after ZCL decoding.

Only the SDK fields used by the callback are modeled. This deliberately does
not claim to test the radio, SDK ABI, address discovery or wire parsing.
"""

from pathlib import Path
import subprocess

import pytest

SDK = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <assert.h>
#include "zigbee/consts.h"

typedef uint8_t u8;
typedef u8 addrExt_t[8];
enum {
    APS_SHORT_SRCADDR_WITHEP = 2, APS_LONG_SRCADDR_WITHEP = 3,
    APS_LONG_DSTADDR_WITHEP = 3, APS_BINDING_TABLE_SIZE = 4,
    ZCL_CLUSTER_GEN_ON_OFF = 6, HA_PROFILE_ID = 0x104,
    ZCL_FRAME_TYPE_PROFILE_CMD = 0, ZCL_FRAME_SERVER_CLIENT_DIR = 1,
    ZCL_CMD_REPORT = 10,
    ZCL_CMD_WRITE = 2, ZCL_CMD_WRITE_NO_RSP = 5
};
typedef struct {
    uint16_t clusterId;
    u8 srcEp, dstAddrMode;
    struct { addrExt_t extAddr; u8 dstEp; } dstExtAddrInfo;
    u8 used;
} aps_binding_entry_t;
static aps_binding_entry_t g_apsBindingTbl[APS_BINDING_TABLE_SIZE];
typedef struct {
    uint16_t profile_id, cluster_id, src_short_addr;
    u8 src_ep, dst_ep, src_addr_mode;
    addrExt_t src_ext_addr;
} info_t;
typedef struct { info_t indInfo; } message_t;
typedef struct {
    message_t *msg;
    void *attrCmd;
    struct {
        u8 cmd;
        struct { struct { u8 manufSpec, type, dir; } bf; } frmCtrl;
    } hdr;
} zclIncoming_t;
typedef struct { uint16_t attrID; u8 dataType; u8 *attrData; } zclReport_t;
typedef struct { u8 numAttr; zclReport_t attrList[2]; } zclReportCmd_t;
typedef struct { u8 numAttr; struct { uint16_t attrID; } attrList[1]; } zclWriteCmd_t;
static const addrExt_t bulbs[2] = {{1,2,3,4,5,6,7,8}, {1,2,3,4,5,6,7,9}};
static int zb_getExtAddrByNwkAddr(uint16_t nwk, addrExt_t out) {
    if (nwk != 100 && nwk != 101) return 1;
    memcpy(out, bulbs[nwk - 100], sizeof(addrExt_t));
    return 0;
}
static int calls, endpoint, value, writes;
static void switch_cluster_on_bound_report(u8 ep, u8 state) {
    calls++;
    endpoint = ep;
    value = state;
}
static void record_write(u8 ep, uint16_t cluster, uint16_t attr) {
    assert(ep == 1 && cluster == 6 && attr == ZCL_ATTR_ONOFF_INDICATOR_MODE);
    writes++;
}
static void (*attribute_change_callback)(u8, uint16_t, uint16_t) = record_write;
"""

CASES = {
    # setup code, expected endpoint (zero means ignore), expected value
    "short_on": ("", 1, 1),
    "short_off": ("state = 0;", 1, 0),
    "middle": ("i->dst_ep = 2; i->src_short_addr = 101;", 2, 1),
    "long": ("i->src_addr_mode = 3; memcpy(i->src_ext_addr, bulbs[0], 8);", 1, 1),
    "wrong_long": ("i->src_addr_mode = 3; memcpy(i->src_ext_addr, bulbs[1], 8);", 0, 0),
    "wrong_short": ("i->src_short_addr = 101;", 0, 0),
    "unknown_short": ("i->src_short_addr = 200;", 0, 0),
    "bad_address_mode": ("i->src_addr_mode = 1;", 0, 0),
    "wrong_source_ep": ("i->src_ep = 2;", 0, 0),
    "swapped_buttons": ("i->dst_ep = 2;", 0, 0),
    "relay_endpoint": ("i->dst_ep = 4;", 0, 0),
    "unused": ("b[0].used = 0;", 0, 0),
    "group": ("b[0].dstAddrMode = 1;", 0, 0),
    "extra_group": ("b[3] = b[0]; b[3].dstAddrMode = 1;", 0, 0),
    "multiple": ("b[3] = b[1]; b[3].srcEp = 1;", 0, 0),
    "unrelated_binding": ("b[3] = b[0]; b[3].clusterId = 8;", 1, 1),
    "last_slot": ("b[3] = b[0]; b[0].used = 0;", 1, 1),
    "wrong_direction": ("m.hdr.frmCtrl.bf.dir = 0;", 0, 0),
    "specific": ("m.hdr.frmCtrl.bf.type = 1;", 0, 0),
    "manufacturer": ("m.hdr.frmCtrl.bf.manufSpec = 1;", 0, 0),
    "profile": ("i->profile_id = 0;", 0, 0),
    "cluster": ("i->cluster_id = 8;", 0, 0),
    "read_response": ("m.hdr.cmd = 1;", 0, 0),
    "no_msg": ("m.msg = NULL;", 0, 0),
    "no_attrs": ("m.attrCmd = NULL;", 0, 0),
    "empty": ("r.numAttr = 0;", 0, 0),
    "wrong_attr": ("r.attrList[0].attrID = 0xff02;", 0, 0),
    "wrong_type": ("r.attrList[0].dataType = 0x20;", 0, 0),
    "no_data": ("r.attrList[0].attrData = NULL;", 0, 0),
    "invalid": ("state = 255;", 0, 0),
    "non_boolean": ("state = 2;", 0, 0),
    "second_attr": ("r.numAttr = 2; r.attrList[0].attrID = 1;", 1, 1),
    "duplicate": ("r.numAttr = 2;", 1, 1),
    "write": ("m.hdr.cmd = 2; m.attrCmd = &w;", 0, 0),
    "write_no_reply": ("m.hdr.cmd = 5; m.attrCmd = &w;", 0, 0),
}

MAIN = r"""
int main(int argc, char **argv) {
    assert(argc == 2);
    aps_binding_entry_t *b = g_apsBindingTbl;
    for (int k = 0; k < 2; k++) {
        b[k] = (aps_binding_entry_t){6, k+1, 3, {{0}, 1}, 1};
        memcpy(b[k].dstExtAddrInfo.extAddr, bulbs[k], 8);
    }
    message_t msg = {{0x104, 6, 100, 1, 1, 2, {0}}};
    info_t *i = &msg.indInfo;
    u8 state = 1;
    zclReportCmd_t r = {1, {{0, 0x10, &state}, {0, 0x10, &state}}};
    zclWriteCmd_t w = {1, {{0xff01}}};
    zclIncoming_t m = {&msg, &r, {10, {{0, 0, 1}}}};
    CASES
    return 1;
}
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    root = Path(__file__).resolve().parents[1] / "src"
    src = (root / "telink/hal/zigbee_zcl.c").read_text()
    callback = src[src.index("static bool report_from_bound_target("):src.index("static void af_rx_callback(")]
    blocks = []
    for case, (setup, ep, state) in CASES.items():
        blocks.append(f"""
        if (!strcmp(argv[1], "{case}")) {{
            {setup}
            zcl_incoming_message_callback(&m);
            assert(calls == {int(ep != 0)} && endpoint == {ep} && value == {state});
            assert(writes == {int(case.startswith('write'))});
            return 0;
        }}""")
    folder = tmp_path_factory.mktemp("telink")
    source = folder / "probe.c"
    source.write_text(SDK + callback + MAIN.replace("CASES", "\n".join(blocks)))
    exe = folder / "probe"
    subprocess.run(["cc", "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(root),
                    str(source), "-o", str(exe)], check=True)
    return exe


@pytest.mark.parametrize("case", CASES)
def test_telink_callback(probe, case):
    subprocess.run([probe, case], check=True)
