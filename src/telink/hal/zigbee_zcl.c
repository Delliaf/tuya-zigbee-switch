#pragma pack(push, 1)
#include "tl_common.h"
#include "zb_api.h"
#include "zcl_cover_switch_config.h"
#include "zcl_include.h"
#include "zcl_multistate_input.h"
#include "zcl_window_covering_custom.h"
#include "zcl_onoff_configuration.h"
#pragma pack(pop)

#include "telink_size_t_hack.h"

#include "hal/zigbee.h"
#include "hal/tasks.h"
#include "hal/timer.h"
#include "telink_zigbee_hal.h"
#include "zigbee/battery_cluster.h"
#include "zigbee/consts.h"
#include "zigbee/switch_cluster.h"

// Storage for Telink endpoint configuration
static af_simple_descriptor_t endpoint_descriptors[MAX_ENDPOINTS];
static u16 in_clusters[MAX_IN_CLUSTERS];
static u16 out_clusters[MAX_OUT_CLUSTERS];
static zcl_specClusterInfo_t cluster_infos[MAX_IN_CLUSTERS + MAX_OUT_CLUSTERS];
static zclAttrInfo_t         attr_tables[MAX_ATTRS];

// HAL state tracking
static hal_zigbee_endpoint *hal_endpoints = NULL;
static uint8_t hal_endpoints_cnt          = 0;
static hal_attribute_change_callback_t attribute_change_callback = NULL;
static hal_zcl_activity_callback_t     zcl_activity_callback     = NULL;

static cluster_registerFunc_t get_register_func_by_cluster_id(u16 cluster_id) {
    if (cluster_id == ZCL_CLUSTER_GEN_BASIC) {
        return zcl_basic_register;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_POWER_CFG ||
        cluster_id == ZCL_CLUSTER_POWER_CFG) {
        return zcl_powerCfg_register;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_IDENTIFY) {
        return zcl_identify_register;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_GROUPS) {
        return zcl_group_register;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_ON_OFF_SWITCH_CONFIG) {
        return zcl_onoff_configuration_register;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_LEVEL_CONTROL) {
        return zcl_level_register;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_ON_OFF) {
        return zcl_onOff_register;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_MULTISTATE_INPUT_BASIC) {
        return zcl_multistate_input_register;
    }
    if (cluster_id == ZCL_CLUSTER_CLOSURES_WINDOW_COVERING) {
        return zcl_windowCovering_custom_register;
    }
    if (cluster_id == ZCL_CLUSTER_COVER_SWITCH_CONFIG) {
        return zcl_cover_switch_config_register;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_POLL_CONTROL) {
        return zcl_pollCtrl_register;
    }
    return NULL;
}

static status_t cmd_callback(u8 endpoint, u16 clusterId, u8 cmdId,
                             void *cmdPayload, u16 cmdPayloadLen) {
    hal_zigbee_cluster *cluster = hal_zigbee_find_cluster(
        hal_endpoints, hal_endpoints_cnt, endpoint, clusterId);

    if (cluster && cluster->cmd_callback) {
        hal_zigbee_cmd_result_t status = cluster->cmd_callback(
            endpoint, clusterId, cmdId, cmdPayload, cmdPayloadLen);
        if (status == HAL_ZIGBEE_CMD_PROCESSED) {
            return ZCL_STA_SUCCESS;
        } else if (status == HAL_ZIGBEE_INVALID_VALUE) {
            return ZCL_STA_INVALID_VALUE;
        } else if (status == HAL_ZIGBEE_MALFORMED_COMMAND) {
            return ZCL_STA_MALFORMED_COMMAND;
        } else if (status == HAL_ZIGBEE_ACTION_DENIED) {
            return ZCL_STA_ACTION_DENIED;
        } else if (status == HAL_ZIGBEE_CMD_SKIPPED) {
            return ZCL_STA_UNSUP_CLUSTER_COMMAND;
        }
    }
    return(ZCL_STA_SUCCESS);
}

static zclIncoming_t *cmd_incoming_from_addr_info(zclIncomingAddrInfo_t *pAddrInfo) {
    // Telink passes &zclIncoming_t.addrInfo into clusterAppCb, so recover the
    // enclosing message to access the raw payload bytes and length.
    return (zclIncoming_t *)((char *)pAddrInfo - offsetof(zclIncoming_t, addrInfo));
}

static status_t cmd_callback_on_off(zclIncomingAddrInfo_t *pAddrInfo, u8 cmdId,
                                    void *cmdPayload) {
    zclIncoming_t *pInMsg = cmd_incoming_from_addr_info(pAddrInfo);

    return cmd_callback(pAddrInfo->dstEp, ZCL_CLUSTER_GEN_ON_OFF, cmdId,
                        pInMsg->pData, pInMsg->dataLen);
}

static status_t cmd_callback_window_covering(zclIncomingAddrInfo_t *pAddrInfo,
                                             u8 cmdId, void *cmdPayload) {
    zclIncoming_t *pInMsg = cmd_incoming_from_addr_info(pAddrInfo);

    return cmd_callback(pAddrInfo->dstEp, ZCL_CLUSTER_CLOSURES_WINDOW_COVERING, cmdId,
                        pInMsg->pData, pInMsg->dataLen);
}

static status_t cmd_callback_level_control(zclIncomingAddrInfo_t *pAddrInfo,
                                           u8 cmdId, void *cmdPayload) {
    zclIncoming_t *pInMsg = cmd_incoming_from_addr_info(pAddrInfo);

    return cmd_callback(pAddrInfo->dstEp, ZCL_CLUSTER_GEN_LEVEL_CONTROL, cmdId,
                        pInMsg->pData, pInMsg->dataLen);
}

static status_t cmd_callback_poll_control(zclIncomingAddrInfo_t *pAddrInfo,
                                          u8 cmdId, void *cmdPayload) {
    zclIncoming_t *pInMsg = cmd_incoming_from_addr_info(pAddrInfo);

    return cmd_callback(pAddrInfo->dstEp, ZCL_CLUSTER_GEN_POLL_CONTROL, cmdId,
                        pInMsg->pData, pInMsg->dataLen);
}

static cluster_forAppCb_t get_cmd_callback_by_cluster_id(u16 cluster_id) {
    if (cluster_id == ZCL_CLUSTER_GEN_LEVEL_CONTROL) { // Level Control cluster
        return cmd_callback_level_control;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_ON_OFF) { // On/Off cluster
        return cmd_callback_on_off;
    }
    if (cluster_id == ZCL_CLUSTER_CLOSURES_WINDOW_COVERING) {
        return cmd_callback_window_covering;
    }
    if (cluster_id == ZCL_CLUSTER_GEN_POLL_CONTROL) {
        return cmd_callback_poll_control;
    }
    return NULL;
}

// Diagnostic format 1RRQQ: RR = report result, QQ = one-shot read result.
// One state machine per button. No heap, repeated toggles or flash writes.
typedef enum {
    FB_IDLE, FB_START, FB_FIRST, FB_RETRY, FB_DEADLINE, FB_POLL
} feedback_phase_t;

typedef struct {
    uint32_t         started;
    uint32_t         due;
    uint32_t         sent;
    uint16_t         interval;
    feedback_phase_t phase;
    u8               seq;
    u8               misses;
    u8               expected;
    u8               observed;
    bool             pending;
    bool             active;
    bool             burst;
    bool             preview;
} feedback_query_t;

static feedback_query_t queries[3];
static uint32_t         feedback_ms;
static uint32_t         feedback_ticks;

static void trace_feedback(u8 ep, bool read, u8 code) {
    if (ep == 0 || ep > 3) {
        return;
    }
    uint16_t old = feedback_status[ep];
    feedback_status[ep] = read ? old - old % 100 + code
                                 : 10000 + code * 100 + old % 100;
}

static u8 single_target(u8 ep, const aps_binding_entry_t **target) {
    *target = NULL;
    for (unsigned i = 0; i < APS_BINDING_TABLE_SIZE; ++i) {
        const aps_binding_entry_t *entry = &g_apsBindingTbl[i];
        if (!entry->used || entry->srcEp != ep ||
            entry->clusterId != ZCL_CLUSTER_GEN_ON_OFF) {
            continue;
        }
        if (entry->dstAddrMode != APS_LONG_DSTADDR_WITHEP) {
            return 12;
        }
        if (*target) {
            return 13;
        }
        *target = entry;
    }
    return *target ? 0 : 11;
}

static u8 check_source(const zclIncoming_t *msg) {
    const aps_binding_entry_t *target;
    u8 result = single_target(msg->msg->indInfo.dst_ep, &target);

    if (result) {
        return result;
    }
    if (target->dstExtAddrInfo.dstEp != msg->msg->indInfo.src_ep) {
        return 14;
    }
    addrExt_t resolved;
    const u8 *source;
    if (msg->msg->indInfo.src_addr_mode == APS_SHORT_SRCADDR_WITHEP) {
        u16 nwk = msg->msg->indInfo.src_short_addr;
        if (zb_getExtAddrByNwkAddr(nwk, resolved) != 0) {
            // Some tables can resolve only the forward mapping.
            addrExt_t bound;
            u16       mapped = 0xffff;
            for (unsigned i = 0; i < sizeof(addrExt_t); ++i) {
                bound[i] = target->dstExtAddrInfo.extAddr[i];
            }
            return nwk < 0xfff8 && zb_getNwkAddrByExtAddr(bound, &mapped) == 0 &&
                   mapped == nwk ? 0 : 15;
        }
        source = resolved;
    } else if (msg->msg->indInfo.src_addr_mode == APS_LONG_SRCADDR_WITHEP) {
        source = msg->msg->indInfo.src_ext_addr;
    } else {
        return 16;
    }
    for (unsigned i = 0; i < sizeof(addrExt_t); ++i) {
        if (target->dstExtAddrInfo.extAddr[i] != source[i]) {
            return 17;
        }
    }
    return 0;
}

static bool local_command(const feedback_query_t *q) {
    return q->phase == FB_FIRST || q->phase == FB_RETRY || q->phase == FB_DEADLINE;
}

static void finish_feedback(u8 ep, bool success) {
    feedback_query_t *q = &queries[ep - 1];

    q->pending = false;
    q->phase   = FB_IDLE;
    if (q->preview) {
        switch_feedback_preview(ep, switch_feedback_state(ep));
        q->preview = false;
    }
    if (success) {
        q->misses = 0;
    } else if (q->misses < 5) {
        ++q->misses;
    }
    // Back off only background requests. A press always gets an immediate check.
    uint32_t pause = ((uint32_t)q->interval * 1000) << q->misses;
    if (pause > 3600000) {
        pause = 3600000;
    }
    q->due = feedback_ms + pause;
}

static bool query_lamp(u8 ep) {
    feedback_query_t *         q = &queries[ep - 1];
    const aps_binding_entry_t *target;
    u8 error = single_target(ep, &target);

    q->pending = false;
    if (error) {
        trace_feedback(ep, true, error);
        return false;
    }
    epInfo_t dst;
    TL_SETSTRUCTCONTENT(dst, 0);
    dst.profileId   = HA_PROFILE_ID;
    dst.dstAddrMode = APS_DSTADDR_EP_NOTPRESETNT;
    u8 attr[2] = { 0, 0 };
    q->seq     = ZCL_SEQ_NUM;
    q->sent    = feedback_ms;
    q->pending = zcl_sendCmd(ep, &dst, ZCL_CLUSTER_GEN_ON_OFF, ZCL_CMD_READ,
                             0, ZCL_FRAME_CLIENT_SERVER_DIR, 1, 0, q->seq,
                             sizeof(attr), attr) == ZCL_STA_SUCCESS;
    trace_feedback(ep, true, q->pending ? 2 : 3);
    return q->pending;
}

static void schedule_feedback(u8 ep, u8 cmd) {
    if (!ep || ep > 3 || !switch_follows_bound(ep) || !zb_isDeviceJoinedNwk()) {
        return;
    }
    const aps_binding_entry_t *target;
    u8 error = single_target(ep, &target);
    if (error) {
        trace_feedback(ep, true, error);
        return;
    }
    feedback_query_t *q = &queries[ep - 1];
    q->burst = local_command(q);
    u8 previous = q->burst ? q->expected : switch_feedback_state(ep);
    q->expected         = cmd == ZCL_CMD_ONOFF_TOGGLE ? !previous : cmd == ZCL_CMD_ONOFF_ON;
    q->observed         = 2;
    q->active           = true;
    q->interval         = feedback_channels[ep].interval_s;
    q->started          = feedback_ms;
    q->pending          = false;
    q->phase            = FB_FIRST;
    q->due              = feedback_ms + 300;
    feedback_status[ep] = 10001;
    if (feedback_channels[ep].optimistic) {
        q->preview = true;
        switch_feedback_preview(ep, q->expected);
    }
}

static void service_feedback(u8 ep, bool joined) {
    feedback_query_t *  q = &queries[ep - 1];
    feedback_channel_t *f = &feedback_channels[ep];

    if (!joined || !switch_follows_bound(ep)) {
        if (q->active) {
            finish_feedback(ep, false);
            q->active = false;
            trace_feedback(ep, true, 6);
        }
        return;
    }
    if (!q->active) {
        q->active   = true;
        q->interval = f->interval_s;
        q->misses   = 0;
        q->phase    = FB_START;
        q->due      = feedback_ms + 5000 + 7500 * (ep - 1);
    }
    if (q->interval != f->interval_s) {
        q->interval = f->interval_s;
        if (q->phase == FB_IDLE || q->phase == FB_POLL) {
            finish_feedback(ep, true);
        }
    }
    if (q->preview && !f->optimistic) {
        switch_feedback_preview(ep, switch_feedback_state(ep));
        q->preview = false;
    }
    if ((int32_t)(feedback_ms - q->due) < 0) {
        return;
    }
    if (local_command(q)) {
        uint32_t elapsed = feedback_ms - q->started;
        if (elapsed >= 3000) {
            if (q->observed <= 1) {
                switch_cluster_on_bound_report(ep, q->observed);
            }
            if (q->pending) {
                trace_feedback(ep, true, 5);
            }
            finish_feedback(ep, q->observed <= 1);
            return;
        }
        query_lamp(ep);
        q->phase = elapsed < 1200 ? FB_RETRY : FB_DEADLINE;
        q->due   = q->started + (elapsed < 1200 ? 1200 : 3000);
    } else if (q->phase == FB_POLL) {
        trace_feedback(ep, true, 5);
        finish_feedback(ep, false);
    } else if (q->phase == FB_START || q->interval) {
        if (query_lamp(ep)) {
            q->phase = FB_POLL;
            q->due   = feedback_ms + 3000;
        } else {
            finish_feedback(ep, false);
        }
    }
}

// Use unsigned deltas before converting ticks to milliseconds: the 16 MHz
// hardware clock wraps every 268 seconds. Long intervals can span many wraps.
void telink_feedback_tick(void) {
    uint32_t ticks = clock_time();
    uint32_t delta = ticks - feedback_ticks;

    if (delta < 10 * CLOCK_16M_SYS_TIMER_CLK_1MS) {
        return;
    }
    uint32_t ms = delta / CLOCK_16M_SYS_TIMER_CLK_1MS;
    feedback_ticks += ms * CLOCK_16M_SYS_TIMER_CLK_1MS;
    feedback_ms    += ms;
    bool joined = zb_isDeviceJoinedNwk();
    for (u8 ep = 1; ep <= 3; ++ep) {
        service_feedback(ep, joined);
    }
}

static void handle_feedback(const zclIncoming_t *msg, bool read) {
    if (!msg->msg || !msg->attrCmd || msg->msg->indInfo.cluster_id != ZCL_CLUSTER_GEN_ON_OFF) {
        return;
    }
    u8 ep = msg->msg->indInfo.dst_ep;
    if (!ep || ep > 3) {
        return;
    }
    feedback_query_t *q = &queries[ep - 1];
    if (read && (!q->pending || msg->hdr.seqNum != q->seq ||
                 (uint32_t)(feedback_ms - q->sent) >= 3000 ||
                 (local_command(q) && (uint32_t)(feedback_ms - q->started) >= 3000))) {
        return;
    }
    if (msg->hdr.frmCtrl.bf.manufSpec || msg->hdr.frmCtrl.bf.type != ZCL_FRAME_TYPE_PROFILE_CMD ||
        msg->hdr.frmCtrl.bf.dir != ZCL_FRAME_SERVER_CLIENT_DIR ||
        msg->msg->indInfo.profile_id != HA_PROFILE_ID) {
        trace_feedback(ep, read, 10);
        return;
    }
    u8 error = check_source(msg);
    if (error || !switch_follows_bound(ep)) {
        trace_feedback(ep, read, error ? error : 19);
        return;
    }
    const u8 *data = NULL;
    if (read) {
        const zclReadRspCmd_t *rsp = msg->attrCmd;
        if (rsp->numAttr == 1 && rsp->attrList[0].attrID == ZCL_ATTR_ONOFF &&
            rsp->attrList[0].status == ZCL_STA_SUCCESS &&
            rsp->attrList[0].dataType == ZCL_DATA_TYPE_BOOLEAN) {
            data = rsp->attrList[0].data;
        }
    } else {
        const zclReportCmd_t *report = msg->attrCmd;
        for (unsigned i = 0; i < report->numAttr; ++i) {
            const zclReport_t *attr = &report->attrList[i];
            if (attr->attrID == ZCL_ATTR_ONOFF && attr->dataType == ZCL_DATA_TYPE_BOOLEAN &&
                attr->attrData && attr->attrData[0] <= 1) {
                data = attr->attrData;
                break;
            }
        }
    }
    if (!data || *data > 1) {
        trace_feedback(ep, read, 18);
        return;
    }
    u8 on = *data;
    if (read) {
        ++feedback_channels[ep].responses;
        q->pending = false;
    } else {
        ++feedback_channels[ep].reports;
    }
    trace_feedback(ep, read, 20 + on);
    if (local_command(q)) {
        // A report has no transaction ID tying it to this press. A burst or
        // a contrary report requires a fresh read before settling the LED.
        if (!read && (q->burst || q->expected != on)) {
            return;
        }
        if (read && q->phase == FB_RETRY && q->expected != on) {
            // A lamp may still be fading. Verify once more at 1.2 s.
            q->observed = on;
            return;
        }
    }
    if (!read && (q->pending || local_command(q))) {
        trace_feedback(ep, true, 4);
    }
    q->preview = false;
    switch_cluster_on_bound_report(ep, on);
    finish_feedback(ep, true);
}

static void zcl_incoming_message_callback(zclIncoming_t *pInHdlrMsg) {
    if (pInHdlrMsg->hdr.cmd == ZCL_CMD_REPORT) {
        handle_feedback(pInHdlrMsg, false);
        return;
    }
    if (pInHdlrMsg->hdr.cmd == ZCL_CMD_READ_RSP) {
        handle_feedback(pInHdlrMsg, true);
        return;
    }
    if (pInHdlrMsg->hdr.cmd == ZCL_CMD_WRITE ||
        pInHdlrMsg->hdr.cmd == ZCL_CMD_WRITE_NO_RSP) {
        if (attribute_change_callback == NULL) {
            return;
        }
        zclWriteCmd_t *writeCmd = (zclWriteCmd_t *)pInHdlrMsg->attrCmd;
        for (u8 i = 0; i < writeCmd->numAttr; i++) {
            attribute_change_callback(pInHdlrMsg->msg->indInfo.dst_ep,
                                      pInHdlrMsg->msg->indInfo.cluster_id,
                                      writeCmd->attrList[i].attrID);
        }
    }
}

static void af_rx_callback(void *arg) {
    if (zcl_activity_callback != NULL) {
        zcl_activity_callback();
    }
    const apsdeDataInd_t *packet = arg;
    if (packet && packet->indInfo.cluster_id == ZCL_CLUSTER_GEN_ON_OFF &&
        packet->asduLen >= 3 && (packet->asdu[0] & 3) == 0) {
        u8 offset = (packet->asdu[0] & 4) ? 4 : 2;
        u8 ep     = packet->indInfo.dst_ep;
        if (ep && ep <= 3 && packet->asduLen > offset && packet->asdu[offset] == ZCL_CMD_REPORT) {
            ++feedback_channels[ep].received;
            trace_feedback(ep, false, 1);
        }
    }
    zcl_rx_handler(arg);
}

void telink_zigbee_hal_zcl_init(hal_zigbee_endpoint *endpoints,
                                uint8_t endpoints_cnt) {
    zcl_init(zcl_incoming_message_callback);
    zcl_reportingTabInit();

    hal_endpoints     = endpoints;
    hal_endpoints_cnt =
        endpoints_cnt < MAX_ENDPOINTS ? endpoints_cnt : MAX_ENDPOINTS;
    af_simple_descriptor_t *endpoint_desc_ptr = endpoint_descriptors;
    u16 *in_cluster_ptr  = in_clusters;
    u16 *out_cluster_ptr = out_clusters;
    zcl_specClusterInfo_t *cluster_info_ptr = cluster_infos;
    zclAttrInfo_t *        attr_table_ptr   = attr_tables;

    for (hal_zigbee_endpoint *endpoint = endpoints;
         endpoint < endpoints + hal_endpoints_cnt; endpoint++) {
        endpoint_desc_ptr->endpoint            = endpoint->endpoint;
        endpoint_desc_ptr->app_profile_id      = endpoint->profile_id;
        endpoint_desc_ptr->app_dev_id          = endpoint->device_id;
        endpoint_desc_ptr->app_dev_ver         = endpoint->device_version;
        endpoint_desc_ptr->app_in_cluster_lst  = in_cluster_ptr;
        endpoint_desc_ptr->app_out_cluster_lst = out_cluster_ptr;

        zcl_specClusterInfo_t *endpoint_first_cluster_ptr = cluster_info_ptr;
        for (hal_zigbee_cluster *cluster = endpoint->clusters;
             cluster < endpoint->clusters + endpoint->cluster_count; cluster++) {
            if (cluster->is_server) {
                *in_cluster_ptr = cluster->cluster_id;
                in_cluster_ptr++;
                endpoint_desc_ptr->app_in_cluster_count++;
            } else {
                *out_cluster_ptr = cluster->cluster_id;
                out_cluster_ptr++;
                endpoint_desc_ptr->app_out_cluster_count++;
            }
            if (cluster->cluster_id == ZCL_CLUSTER_OTA) {
                continue;
            }
            cluster_info_ptr->clusterId           = cluster->cluster_id;
            cluster_info_ptr->manuCode            = 0;
            cluster_info_ptr->attrTbl             = attr_table_ptr;
            cluster_info_ptr->attrNum             = 0;
            cluster_info_ptr->clusterRegisterFunc =
                get_register_func_by_cluster_id(cluster->cluster_id);
            cluster_info_ptr->clusterAppCb =
                get_cmd_callback_by_cluster_id(cluster->cluster_id);
            for (hal_zigbee_attribute *attr = cluster->attributes;
                 attr < cluster->attributes + cluster->attribute_count; attr++) {
                attr_table_ptr->id     = attr->attribute_id;
                attr_table_ptr->type   = attr->data_type_id;
                attr_table_ptr->access =
                    ACCESS_CONTROL_READ | ACCESS_CONTROL_REPORTABLE;
                if (attr->flag == ATTR_WRITABLE) {
                    attr_table_ptr->access |= ACCESS_CONTROL_WRITE;
                }
                attr_table_ptr->data = attr->value;
                attr_table_ptr++;
                cluster_info_ptr->attrNum++;
            }

            cluster_info_ptr++;
        }
        af_endpointRegister(endpoint->endpoint, endpoint_desc_ptr,
                            af_rx_callback, NULL);
        u8 cluster_count = cluster_info_ptr - endpoint_first_cluster_ptr;
        zcl_register(endpoint->endpoint, cluster_count, endpoint_first_cluster_ptr);

        endpoint_desc_ptr++;
    }
}

void hal_zigbee_notify_attribute_changed(uint8_t endpoint, uint16_t cluster_id,
                                         uint16_t attribute_id) {
    report_handler(); // Trigger reporting if needed
}

hal_zigbee_status_t hal_zigbee_send_cmd_to_bindings(const hal_zigbee_cmd *cmd) {
    epInfo_t dstEpInfo;

    TL_SETSTRUCTCONTENT(dstEpInfo, 0);

    dstEpInfo.profileId   = HA_PROFILE_ID;
    dstEpInfo.dstAddrMode = APS_DSTADDR_EP_NOTPRESETNT;
    u8 result = zcl_sendCmd(cmd->endpoint, &dstEpInfo, cmd->cluster_id, cmd->command_id,
                            cmd->cluster_specific,
                            cmd->direction == HAL_ZIGBEE_DIR_CLIENT_TO_SERVER
                  ? ZCL_FRAME_CLIENT_SERVER_DIR
                  : ZCL_FRAME_SERVER_CLIENT_DIR,
                            cmd->disable_default_rsp, cmd->manufacturer_code, ZCL_SEQ_NUM,
                            cmd->payload_len, (u8 *)cmd->payload);

    if (result == ZCL_STA_SUCCESS && cmd->cluster_id == ZCL_CLUSTER_GEN_ON_OFF &&
        cmd->cluster_specific && cmd->command_id <= ZCL_CMD_ONOFF_TOGGLE &&
        cmd->direction == HAL_ZIGBEE_DIR_CLIENT_TO_SERVER) {
        schedule_feedback(cmd->endpoint, cmd->command_id);
    }
    return HAL_ZIGBEE_OK;
}

hal_zigbee_status_t
hal_zigbee_send_report_attr(uint8_t endpoint, uint16_t cluster_id,
                            uint16_t attr_id, uint8_t zcl_type_id,
                            const void *value, uint8_t value_len) {
    if (zb_isDeviceJoinedNwk()) {
        epInfo_t dstEpInfo;
        TL_SETSTRUCTCONTENT(dstEpInfo, 0);

        dstEpInfo.profileId   = HA_PROFILE_ID;
        dstEpInfo.dstAddrMode = APS_DSTADDR_EP_NOTPRESETNT;

        zclAttrInfo_t *pAttrEntry;
        pAttrEntry = zcl_findAttribute(endpoint, cluster_id, attr_id);
        zcl_sendReportCmd(endpoint, &dstEpInfo, TRUE, ZCL_FRAME_SERVER_CLIENT_DIR,
                          cluster_id, pAttrEntry->id, pAttrEntry->type,
                          pAttrEntry->data);
    }
    return HAL_ZIGBEE_OK;
}

void hal_zigbee_register_on_attribute_change_callback(
    hal_attribute_change_callback_t callback) {
    attribute_change_callback = callback;
}

void hal_zigbee_register_on_zcl_activity_callback(hal_zcl_activity_callback_t callback) {
    zcl_activity_callback = callback;
}

// Internal interface functions

af_simple_descriptor_t *telink_zigbee_hal_zcl_get_descriptors(void) {
    return endpoint_descriptors;
}
