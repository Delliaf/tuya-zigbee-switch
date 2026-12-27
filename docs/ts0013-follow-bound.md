# TS0013-BS follow-bound indicator (experimental)

Based on upstream romasku/tuya-zigbee-switch commit
c02f5ff50d1b274c2b63c74f7db275b329ae7213 and the Telink prototype discussed
in [upstream issue #611](https://github.com/romasku/tuya-zigbee-switch/issues/611)
by ZoliMax ([prototype](https://github.com/ZoliMax/ts0003-ds112/tree/b88783d444109086cdf0e50cdf83ac1a51913252)).

## Target
BSEED TS0013-BS, manufacturer 5e5ptb24, Router, Telink TLSR8258,
OTA manufacturer 4417, image type 43570. Existing config string:
`5e5ptb24;TS0013-BS;LD2;SB6u;RD3;IC3;SA0u;RD7;IC2;SA1u;RC0;IB5;M;`

## Behavior
- Indicator modes same/opposite/manual retain their original semantics.
- manual_no_flash allows independent manual LED control without button flashes.
- follow_bound uses valid server-to-client Boolean OnOff attribute reports from
  exactly one unicast target of the corresponding button. Group or multiple
  bindings are deliberately rejected. A report controls the LED, not the relay.
- The physical relay mode and relay index are independent of indicator mode.
- Reports do not write NVM or emit additional OnOff commands.
- The first report is required for synchronization; after restart or packet loss,
  the LED may be stale until the next report. No polling is implemented.

## Test procedure
1. Keep the existing switch-to-bulb bindings and bulb-to-coordinator bindings.
   Add a reverse genOnOff bind from each bulb EP1 to the corresponding switch
   button EP1 or EP2. Use reporting min 0, max 3600.
2. Install the matching converter and normal OTA, then select follow_bound on
   relay_left and relay_middle indicator modes. Keep relay_right mode same.
3. Toggle each lamp from its button, then from an independent Zigbee controller;
   verify the corresponding LED follows and neither local relay changes.
4. Verify long-press relay control and normal right-button relay/LED behavior.
5. Before downgrading, if the device still responds, set indicator modes back
   to same. Temporarily use index_ts0013_router_rollback.json to offer the
   original 1.1.3 forced OTA and restore the original converter/index afterwards.
   A failed firmware that cannot rejoin/respond to OTA may require wired recovery.

## Validation
Host simulator: 240 tests passed, including the exact TS0013-BS GPIO map with
relay mode long_press, independent LED feedback for two channels and unchanged
right channel. Stub report injection bypasses the Telink radio source-validation
path. Actual hardware compilation and over-the-air behavior must be verified
separately before claiming success. Do not flash a binary for another board.
