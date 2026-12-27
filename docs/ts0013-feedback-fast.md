# TS0013-BS Router 1.1.6

For the BSEED 5e5ptb24 three-button router on this fork. Keep the existing
OnOff unicast bindings from switch endpoints 1 and 2 to one bulb each.
Leave relay 3 in same mode. No relay modes or startup policies are changed.

Use zigbee2mqtt/ota/index_ts0013_fast.json as the custom index.
Keep the existing follow_bound mode on the first two indicators. The 1.1.5
converter can use the defaults. Replace it with this branch's switch_custom.js
and restart Zigbee2MQTT for settings and counters. Do not install two copies.

* A local OnOff command previews its predicted result on the physical LED.
  An action configured for short_press fires on release. Long press behavior
  remains entirely controlled by the existing binding and relay settings.
* A matching report can confirm the result. Otherwise the button reads OnOff
  at 300 ms and, if necessary, again at 1200 ms. Only reads are retried.
  A conflicting early response gets a second check. Without feedback after
  3 s the LED returns to the last confirmed state. A burst is checked by read.
* Optimistic indicator (0xff07) defaults to ON for the first two buttons.
  OFF waits for confirmation. Feedback interval (0xff08) defaults to 15 s.
  0 disables periodic polling, keeping startup and command checks.
  Startup checks are staggered at 5 and 12.5 s. Failed background reads
  back off to 32 times the configured interval, capped at one hour.
* To test autonomous reports, leave coordinator bindings intact and bind
  each bulb's OnOff server back to its corresponding switch button endpoint.
  Set interval to 0, wait 15 s and refresh the diagnostics. Toggle the bulb
  through the coordinator without touching the button. Refresh again.
  Lamp reports (0xff09) counts accepted OnOff reports. Lamp reads (0xff0a)
  counts accepted read replies. Raw reports (0xff0b) counts incoming OnOff
  report frames before attribute and sender checks. Counters are volatile.
  If only raw reports increase, check the source, binding and diagnostics.
  If neither increases, inspect coordinator debug logs for attributeReport
  vs readResponse. MQTT state alone does not establish delivery to the switch.
  Restore the 15 s interval if reports are unreliable.

The separate index_ts0013_fast_rollback.json is for one-time return to
1.1.5-26882e7d only. Its OTA header advertises 0xffffffff. Remove this index
immediately after the update and restore the previous converter. OTA recovery
requires a responsive Zigbee device. Power loss or reboot can affect relay
states according to the configured startup policy.
