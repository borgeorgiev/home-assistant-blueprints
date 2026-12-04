# Bathroom fan controller

The fan runs while the manual timer is active OR the humidity demand helper is on. Humidity strictly above 60% sets demand, strictly below 58% clears it, and readings between or exactly at those thresholds preserve demand. Both thresholds and the manual duration (10 minutes by default) are configurable. There is no humidity runtime limit. Temperature and corridor humidity are not used.

## Installation

1. Use Home Assistant 2024.10 or later. Copy `bathroom_fan_humidity_manual.yaml` to `/config/blueprints/automation/custom/bathroom_fan_humidity_manual.yaml`. Reload automations after installation or replacement.
2. Create dedicated Timer and Toggle helpers. Enable **Restore state and time when Home Assistant starts** on the timer. Leave the Toggle set to restore its previous state. Alternatively merge `examples/bathroom_fan_helpers.yaml` into `configuration.yaml`, avoiding duplicate top-level keys, check configuration and restart. The input button is optional and provides a dashboard test trigger.
3. Verify the relay and humidity entity IDs in Developer Tools → States. Confirm the relay belongs to the actual bathroom Shelly and record its model, generation and firmware on its device page. Display names alone do not establish entity IDs or hardware models. Connected read-only context confirmed `Bathroom Ventilator` and `Термометър Баня Humidity`, but did not expose their IDs or the model.
4. Create an automation from the blueprint. Select the relay, bathroom humidity sensor and dedicated helpers. Set OFF below ON. Select the actual Shelly single-press device trigger. If unavailable, listen to `shelly.click` in Developer Tools → Events, press the button, and build an event trigger filtered to that device/channel and one press type. Event names and payloads vary by generation; do not copy guessed values. Avoid triggering on both press/release or both a device trigger and its underlying event. Do not use relay state as a manual trigger or assign a manual trigger the reserved ID `reconcile`.
5. `examples/bathroom_fan_automation.yaml` is a complete example using the optional input button. Replace illustrative entity IDs, then add the verified physical button trigger in the automation editor. Disable the existing Home Assistant 10-minute shutdown automation at cutover; otherwise it can switch the fan off during humidity demand. The Shelly physical input remains a direct relay control. Use one combined Home Assistant controller and dedicated helpers.
6. Preserve every existing Shelly setting. Do not introduce Detached mode or scripting. The existing 10-minute shutdown is in Home Assistant and is replaced by this controller. Before cutover, verify the input events below. Save the old automation configuration and leave it enabled until the replacement is ready; disable it immediately before enabling the replacement. To roll back, disable the replacement and re-enable the old automation.
7. Run configuration checking, reload automations, inspect traces, and execute the acceptance checks below before relying on the controller. **Run actions** reconciles state only; it does not simulate a manual button press.

## Reliability and review findings

The supplied v1.0 already uses the documented trigger-list merge syntax with the correct 2024.10 minimum. Separate latch memory avoids confusing a manual fan start with humidity demand. Timer state changes include expiration, cancel, pause and restart; a separate `timer.finished` trigger is unnecessary. Startup and the once-per-minute reconciliation recover even when expiration events were missed while Home Assistant was offline. Restored timers retain their scheduled end time; downtime does not add runtime. Toggle restore requires omitting YAML `initial`. A new helper with no saved state starts off.

v1.1 removes an unused humidity variable and prevents OFF commands unless the timer is known idle/paused and the humidity helper is confirmed off. Missing helpers at startup therefore cannot be interpreted as proof that the fan should stop. Latch writes use `continue_on_error` so a runtime service failure does not block a valid manual demand from reaching the relay. A failed latch clear conservatively keeps the fan on until reconciliation succeeds. Setup/configuration errors can still stop execution; correct missing helpers before use.

`queued` serializes runs, so one run cannot cancel another partway through starting the timer. Humidity is read when each run executes, rather than captured when queued. Helper/relay changes caused by this automation add reconciliation runs but do not reset the manual timer. There are no waits or delays. Queues have a finite 30-run capacity; flooding events can drop presses and produces warnings. Filter triggers properly. A queued press starts its duration when processed, normally immediately.

Relay commands are sent only for known opposite states. Unavailable relays are retried on recovery or the next minute. Invalid, out-of-range, unknown or unavailable humidity readings retain the last demand; manual presses still work. A timer start failure aborts that run rather than pretending a manual duration was recorded. Pausing the timer removes manual demand until resumed. External helper manipulation is unsupported normal operation.

Relay service calls and state checks are not atomic. A new demand arriving during an OFF call can cause a brief transition before the queued run restores ON. The controller cannot guarantee uninterrupted power across network outages, relay reboots or commands from another controller. Periodic reconciliation repairs state once communication returns; it cannot operate while Home Assistant is stopped. Normal manual expiry while humidity demand is already active sends no OFF command. Invalid threshold order stops the run with an error before any timer or relay action; fix the inputs to restore operation.

## Physical input identification and outage behavior

Preserve the existing Shelly switch configuration and direct physical button operation independently of Home Assistant. The existing 10-minute shutdown belongs to Home Assistant, so timed shutdown and humidity regulation will be unavailable while Home Assistant is stopped. A fan switched on physically during an outage can remain on until Home Assistant returns. Missed input events are not reconstructed as a manual timer on startup.

The manual trigger must describe the INPUT, not the output relay. A verified Shelly device press trigger or `shelly.click` event filtered to the exact device, input channel and press type distinguishes input presses from `switch.turn_on` commands. Home Assistant documents model-dependent click events and input entities; the current model and input mode remain unverified. If an independent input binary sensor already exists, its press edge may be usable, provided it changes on every press even with the output ON. Do not change input mode to obtain an entity.

In Developer Tools, observe the existing input while (a) pressing with the relay OFF, (b) pressing with it ON, and (c) turning the relay on through Home Assistant without pressing. Cases (a) and (b) must each produce one selected manual trigger, and (c) must produce none. Capture the actual event payload and configure its exact filter. If using an event entity state trigger, exclude startup/unknown/unavailable transitions and filter the actual press event type; an unfiltered timestamp trigger can count release and restore events. Do not infer input provenance from `context.user_id`, `parent_id`, or an output ON edge: these do not reliably distinguish every physical activation and cannot detect an ON-to-ON repeated press.

If no independent physical-input event is exposed under the unchanged configuration, repeated-press timer reset cannot be implemented reliably from relay state alone. Installation remains conditional on this check. The connector used here cannot inspect the registry, input events, existing automation YAML or firmware, and cannot perform the cutover.

If the existing button toggles an ON relay OFF, the controller can restore ON while demand remains, but cannot prevent the physical interruption without changing device behavior. Likewise a physical ON state update may arrive before its input event, letting reconciliation briefly switch OFF before the press starts the timer. Queuing prevents overlapping automation runs, not device/event transport races. Verify ordering on the actual device. The strict uninterrupted-operation requirement is conditional on existing input behavior and event delivery; do not claim it is guaranteed by this blueprint alone.

## Acceptance checks

Use a spare test switch and a temporary numeric helper exposed as a template humidity sensor where possible. Do not overwrite real sensor states as a lasting configuration. Choose a one-minute manual duration for quick checks, then restore 10 minutes. Inspect automation traces, helper state and relay action history. These are installation checks; local template tests do not establish real hardware behavior.

| Check | Expected |
|---|---|
| 50%, press | Timer active, fan ON |
| Press again halfway through | Full duration restarted |
| Rise above 60% with idle timer | Latch ON, fan ON |
| Manual expiry at 75% | Fan stays ON, no OFF command |
| Drop below 58% during manual run | Latch OFF, fan ON until manual expiry |
| Below 58%, idle timer | Fan OFF |
| 65% → 59% | Latch remains ON |
| 50% → 59% | Latch remains OFF |
| Exactly 58% or 60% | Previous latch preserved |
| Press during humidity operation | Timer starts/resets, no interruption |
| Restart with timer active | Remaining duration restored, state reconciled |
| Timer expires while HA stopped | On startup, fan follows humidity alone |
| Restart in deadband, latch previously ON/OFF | Previous latch preserved |
| Sensor unknown/unavailable/invalid | Previous latch preserved; manual works |
| Relay forced OFF during demand | Restored ON on state change/reconciliation |
| Relay unavailable then available | Correct state restored when reachable |
| Timer/latch unknown while fan ON | No OFF until both demands are resolved |
| OFF threshold >= ON threshold | Trace error; no relay or timer command |
| Run actions in UI | Reconcile only; timer not restarted |
| HA stopped, physical button pressed | Direct physical operation preserved; HA timer unavailable |
| Humidity turns relay ON without a press | Manual timer remains idle |
| Physical press while relay ON | Exactly one input event, timer reset; record any physical toggle |
| Physical ON reported before input event | Inspect for interruption; must pass before relying on strict continuity |

## Documentation checked

Local verification: install `tests/requirements.txt`, then run `python tests/test_bathroom_fan.py`. Seven tests execute the actual YAML action tree and templates with mocked entity states/services, including a 56-case humidity/timer/latch matrix, manual restart, overlapping demands, output activation without manual demand, invalid thresholds and unknown helper recovery. YAML parsing and these simulations pass. They do not validate Home Assistant's complete schema, device event delivery, restoration implementation or physical input behavior; run the installation checks above on the actual system.

Reviewed against current official documentation on 2026-12-04:

- [Trigger merging and IDs](https://www.home-assistant.io/docs/automation/trigger/)
- [Trigger selector](https://www.home-assistant.io/docs/blueprint/selectors/#trigger-selector)
- [Timer restoration, restart and expiration](https://www.home-assistant.io/integrations/timer/)
- [Toggle restoration](https://www.home-assistant.io/integrations/input_boolean/)
- [Queued automation mode](https://www.home-assistant.io/docs/automation/modes/)
- [Shelly input events](https://www.home-assistant.io/integrations/shelly/)

