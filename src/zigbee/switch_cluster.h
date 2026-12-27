#ifndef _SWITCH_CLUSTER_H_
#define _SWITCH_CLUSTER_H_

#include "base_components/button.h"
#include "base_components/led.h"
#include "hal/zigbee.h"
#include <stdint.h>

typedef struct {
    uint8_t  mode;
    uint8_t  action;
    uint8_t  relay_mode;
    uint8_t  relay_index;
    uint16_t button_long_press_duration;
    uint8_t  level_move_rate;
    uint8_t  binded_mode;
} zigbee_switch_cluster_config;

typedef struct {
    uint8_t              switch_idx;
    uint8_t              endpoint;
    uint8_t              mode;
    uint8_t              action;
    uint8_t              relay_mode;
    uint8_t              relay_index;
    uint8_t              binded_mode;
    button_t *           button;
    hal_zigbee_attribute attr_infos[14];
    uint16_t             multistate_state;
    hal_zigbee_attribute multistate_attr_infos[4];
    uint8_t              level_move_rate;
    uint8_t              level_move_direction;
    led_t *              indicator_led;
} zigbee_switch_cluster;

void switch_cluster_add_to_endpoint(zigbee_switch_cluster *cluster,
                                    hal_zigbee_endpoint *endpoint);

void switch_cluster_callback_attr_write_trampoline(uint8_t endpoint,
                                                   uint16_t attribute_id);

void update_switch_clusters(void);

typedef struct {
    uint16_t interval_s;
    uint16_t reports;
    uint16_t responses;
    uint16_t received;
    uint8_t  optimistic;
} feedback_channel_t;

extern feedback_channel_t feedback_channels[4];
extern uint16_t           feedback_status[10];
uint8_t switch_feedback_state(uint8_t ep);
void switch_feedback_preview(uint8_t ep, uint8_t on);
void telink_feedback_tick(void);
bool switch_follows_bound(uint8_t ep);

// Called only after the HAL has verified the sender against a local binding.
void switch_cluster_on_bound_report(uint8_t switch_ep, uint8_t on);

#endif
