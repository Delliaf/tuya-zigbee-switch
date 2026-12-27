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
    ZCL_CMD_READ_RSP = 1, ZCL_CMD_REPORT = 10,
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
        u8 cmd, seqNum;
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
typedef uint16_t u16;
typedef struct { u8 numAttr; struct { u16 attrID; u8 status, dataType; u8 *data; } attrList[1]; } zclReadRspCmd_t;
typedef struct { void (*handler)(void *); void *arg; } hal_task_t;
typedef struct { u16 profileId; u8 dstAddrMode; } epInfo_t;
enum { ZCL_CMD_READ = 0, ZCL_FRAME_CLIENT_SERVER_DIR = 0, ZCL_STA_SUCCESS = 0,
       APS_DSTADDR_EP_NOTPRESETNT = 0 };
static uint16_t feedback_status[10];
static int sends_ep1, sends, disabled, disconnected, failed, forward;
static u8 counter;
#define ZCL_SEQ_NUM (counter++)
static uint32_t now;
#define CLOCK_16M_SYS_TIMER_CLK_1MS 16000u
#define TL_SETSTRUCTCONTENT(dst, v) memset(&(dst), (v), sizeof(dst))
static uint32_t clock_time(void) { return now*16000u; }
typedef struct { uint16_t interval_s, reports, responses, received; u8 optimistic; } feedback_channel_t;
static feedback_channel_t feedback_channels[4];
static u8 confirmed[4], led[4];
static u8 switch_feedback_state(u8 ep) { return confirmed[ep]; }
static void switch_feedback_preview(u8 ep, u8 on) { led[ep] = on; }
static bool switch_follows_bound(u8 ep) { return ep < 3 && !disabled; }
static bool zb_isDeviceJoinedNwk(void) { return !disconnected; }
typedef struct { info_t indInfo; u8 asduLen, asdu[8]; } apsdeDataInd_t;
static void (*zcl_activity_callback)(void);
static void zcl_rx_handler(void *arg) { assert(arg); }
static int zb_getNwkAddrByExtAddr(addrExt_t a, u16 *nwk) {
    if (!forward || memcmp(a, bulbs[0], 8)) return 1;
    *nwk = 103;
    return 0;
}
static u8 zcl_sendCmd(u8 ep, epInfo_t *dst, u16 cl, u8 cmd, u8 specific, u8 dir,
                      u8 no_rsp, u16 mfr, u8 seq, u16 len, u8 *payload) {
    assert((ep == 1 || ep == 2) && dst->profileId == 0x104 && !dst->dstAddrMode && cl == 6);
    assert(!cmd && !specific && !dir && no_rsp && !mfr && seq == counter-1);
    assert(len == 2 && !payload[0] && !payload[1]);
    if (ep == 1) sends_ep1++;
    sends++;
    return failed;
}
static int calls, endpoint, value, writes;
static void switch_cluster_on_bound_report(u8 ep, u8 state) {
    confirmed[ep] = led[ep] = state;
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
    "forward_lookup": ("forward = 1; i->src_short_addr = 103;", 1, 1),
    "wrong_forward": ("forward = 1; i->src_short_addr = 104;", 0, 0),
    "disabled": ("disabled = 1;", 0, 0),
    "out_of_range": ("i->dst_ep = 255;", 0, 0),
    "zero": ("i->dst_ep = 0;", 0, 0),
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
    zclIncoming_t m = {&msg, &r, {10, 0, {{0, 0, 1}}}};
    feedback_channel_t *f = &feedback_channels[1];
    f->optimistic = 1;
    f->interval_s = 15;
    feedback_query_t *q = &queries[0];
    zclReadRspCmd_t rsp = {1, {{0, 0, 0x10, &state}}};
    #define PRESS() schedule_feedback(1, ZCL_CMD_ONOFF_TOGGLE)
    #define STEP(ms) do { now += (ms); telink_feedback_tick(); } while(0)
    #define REPORT(v) do { state=(v); m.hdr.cmd=10; m.attrCmd=&r; zcl_incoming_message_callback(&m); } while(0)
    #define REPLY(v,seqno) do { state=(v); m.hdr.cmd=1; m.hdr.seqNum=(seqno); m.attrCmd=&rsp; zcl_incoming_message_callback(&m); } while(0)
    if (!strcmp(argv[1], "queries")) {
        schedule_feedback(0, 2);
        schedule_feedback(255, 2);
        schedule_feedback(3, 2);
        PRESS();
        assert(led[1] && !confirmed[1] && !queries[2].active);
        REPORT(1);
        STEP(300);
        assert(calls == 1 && !sends && feedback_status[1] == 12104);
        PRESS();
        disconnected = 1;
        STEP(300);
        assert(!sends && feedback_status[1] == 10006 && led[1]);
        disconnected = 0;
        b[2] = b[0];
        PRESS();
        assert(!sends && led[1] && feedback_status[1] == 10013);
        b[2].used = 0;
        failed = 1;
        PRESS();
        STEP(300);
        assert(sends == 1 && !q->pending && feedback_status[1] == 10003);
        failed = 0;
        STEP(900);
        assert(sends == 2 && q->pending && feedback_status[1] == 10002);
        REPLY(0, q->seq + 1);
        assert(calls == 1 && q->pending);
        i->src_short_addr = 101;
        REPLY(0, q->seq);
        assert(calls == 1 && q->pending && feedback_status[1] == 10017);
        i->src_short_addr = 100;
        rsp.attrList[0].status = 1;
        REPLY(0, q->seq);
        assert(calls == 1 && feedback_status[1] == 10018);
        rsp.attrList[0].status = 0;
        REPLY(0, q->seq);
        assert(calls == 2 && value == 0 && !q->pending && feedback_status[1] == 10020);
        PRESS();
        STEP(300);
        STEP(4500);
        REPLY(1, q->seq);
        assert(calls == 2 && !led[1]);
        PRESS();
        STEP(300);
        REPORT(1);
        assert(calls == 3 && value == 1 && !q->pending);
        REPLY(0, q->seq);
        assert(calls == 3 && value == 1);
        return 0;
    }
    if (!strcmp(argv[1], "timeout")) {
        PRESS();
        STEP(290);
        assert(!sends && led[1] && !confirmed[1]);
        STEP(10);
        assert(sends == 1);
        STEP(900);
        assert(sends == 2);
        STEP(1790);
        assert(led[1]);
        STEP(10);
        assert(!led[1] && !calls && !q->pending && sends == 2);
        REPORT(1);
        PRESS();
        assert(!led[1]);
        STEP(3000);
        assert(led[1] && confirmed[1]);
        return 0;
    }
    if (!strcmp(argv[1], "race")) {
        PRESS();
        STEP(300);
        u8 old = q->seq;
        PRESS();
        assert(!led[1]);
        REPORT(1);
        assert(!led[1]);
        STEP(300);
        REPLY(1, old);
        assert(!calls && !led[1]);
        REPLY(0, q->seq);
        assert(calls == 1 && !led[1] && f->responses == 1);
        PRESS();
        STEP(300);
        REPLY(0, q->seq);
        assert(led[1] && !confirmed[1]);
        STEP(900);
        REPLY(1, q->seq);
        assert(led[1] && confirmed[1] && sends == 4);
        return 0;
    }
    if (!strcmp(argv[1], "idle")) {
        STEP(10);
        STEP(5000);
        assert(sends == 1);
        REPLY(1, q->seq);
        assert(led[1] && f->responses == 1 && f->reports == 0);
        STEP(7500);
        assert(sends == 2 && queries[1].pending);
        REPORT(0);
        assert(!led[1] && f->reports == 1);
        STEP(7500);
        assert(sends == 2);
        STEP(7500);
        assert(sends == 3);
        STEP(3000);
        assert(q->misses == 1 && !led[1]);
        STEP(29000);
        assert(sends == 3);
        STEP(1000);
        assert(sends == 4);
        return 0;
    }
    if (!strcmp(argv[1], "settings")) {
        f->optimistic = 0;
        f->interval_s = 0;
        PRESS();
        assert(!led[1]);
        STEP(300);
        REPLY(1, q->seq);
        STEP(60000);
        assert(led[1] && sends_ep1 == 1);
        PRESS();
        disabled = 1;
        STEP(300);
        assert(sends_ep1 == 1 && !q->active);
        return 0;
    }
    if (!strcmp(argv[1], "wrap")) {
        STEP(268400);
        PRESS();
        STEP(300);
        assert(sends == 1 && q->pending);
        REPLY(1, q->seq);
        assert(led[1] && confirmed[1]);
        return 0;
    }
    if (!strcmp(argv[1], "raw")) {
        apsdeDataInd_t frame = {msg.indInfo, 6, {0x18, 123, 10}};
        af_rx_callback(&frame);
        assert(f->received == 1 && f->reports == 0);
        frame.asdu[2] = 1;
        af_rx_callback(&frame);
        frame.indInfo.dst_ep = 255;
        frame.asdu[2] = 10;
        af_rx_callback(&frame);
        assert(f->received == 1 && !calls);
        REPORT(1);
        assert(led[1] && f->reports == 1 && !f->responses);
        return 0;
    }
    CASES
    return 1;
}
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    root = Path(__file__).resolve().parents[1] / "src"
    src = (root / "telink/hal/zigbee_zcl.c").read_text()
    callback = src[src.index("// Diagnostic format 1RRQQ"):src.index("void telink_zigbee_hal_zcl_init(")]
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


@pytest.mark.parametrize("case", [*CASES, "queries", "timeout", "race", "idle", "settings", "wrap", "raw"])
def test_telink_callback(probe, case):
    subprocess.run([probe, case], check=True)
