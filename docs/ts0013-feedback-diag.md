# TS0013-BS diagnostic build 1.1.5

Experimental router OTA for 5e5ptb24. Use index_ts0013_diag.json and the
existing follow_bound converter. This branch does not publish to the regular
index. No stored configuration format changes.

For each button endpoint read genOnOffSwitchCfg attribute 65286 (0xff06,
uint16) via MQTT, e.g. zigbee2mqtt/<device>/1/set with
`{"read":{"cluster":"genOnOffSwitchCfg","attributes":[65286],"state_property":"feedback_ep1"}}`.

The decimal value 1RRQQ encodes the most recent report RR and read status QQ.
A new local OnOff command in follow_bound resets both fields and starts a
750 ms one-shot timer. A valid report cancels the need to query. Otherwise the
device sends a Read Attributes request to the single OnOff binding. Only a
matching, timely response can change the indicator. Commands from other
controllers still require lamp reporting. No periodic polling.

- 00: no observation since boot or last local command
- RR 01: report reached the AF callback but no decoded result yet
- QQ 01: timer armed, 02: read sent without a matched response yet,
  03: send failed, 04: superseded by report, 06: offline or mode changed
- 10: unexpected frame flags or profile
- 11: no matching outbound binding, 12: group or unsupported destination,
  13: multiple bindings
- 14: source endpoint mismatch, 15: address lookup failed,
  16: unsupported source mode, 17: different IEEE
- 18: invalid or unavailable boolean, 19: inactive indicator mode
- 20: accepted OFF, 21: accepted ON

Read after each step. An external toggle updates RR only if received.
Before rollback to upstream 1.1.3, restore indicator modes to same.
