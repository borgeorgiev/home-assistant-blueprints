"""Execute the blueprint action tree with mocked HA states/services.

Run with Python, PyYAML and Jinja2. Not a Home Assistant schema/runtime test.
"""
from pathlib import Path
import unittest
import yaml
from jinja2.nativetypes import NativeEnvironment

ROOT = Path(__file__).resolve().parents[1]


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor('!input', lambda loader, node: ('input', loader.construct_scalar(node)))
BLUEPRINT = yaml.load((ROOT / 'bathroom_fan_humidity_manual.yaml').read_text(), Loader)


class Controller:
    def __init__(self, humidity='50', latch='off', timer='idle', relay='off'):
        self.inputs = dict(fan_entity='switch.fan', humidity_sensor='sensor.rh',
                           manual_timer='timer.manual', humidity_latch='input_boolean.demand',
                           manual_minutes=10, humidity_on=60, humidity_off=58)
        self.states = dict(zip(['sensor.rh', 'input_boolean.demand', 'timer.manual', 'switch.fan'],
                               [str(humidity), latch, timer, relay]))
        self.calls = []
        self.env = NativeEnvironment()

    def render(self, value, context):
        if isinstance(value, tuple):
            return self.inputs[value[1]]
        if isinstance(value, str):
            rendered = self.env.from_string(value).render(**context)
            # HA strips template output before parsing native literals.
            if isinstance(rendered, str):
                import ast
                try:
                    return ast.literal_eval(rendered.strip())
                except (ValueError, SyntaxError):
                    return rendered.strip()
            return rendered
        return value

    def conditions(self, conditions, context):
        return all(self.render(c['value_template'], context) for c in conditions)

    def execute(self, steps, context):
        for step in steps:
            if 'variables' in step:
                for key, value in step['variables'].items():
                    context[key] = self.render(value, context)
            elif 'if' in step:
                if self.conditions(step['if'], context):
                    self.execute(step['then'], context)
            elif 'choose' in step:
                for branch in step['choose']:
                    if self.conditions(branch['conditions'], context):
                        self.execute(branch['sequence'], context)
                        break
            elif 'stop' in step:
                raise ValueError(step['stop'])
            elif 'action' in step:
                action = step['action']
                entity = self.render(step['target']['entity_id'], context)
                self.calls.append((action, entity))
                if action == 'timer.start':
                    self.duration = self.render(step['data']['duration'], context)
                    self.states[entity] = 'active'
                elif action == 'timer.cancel':
                    self.states[entity] = 'idle'
                else:
                    self.states[entity] = 'on' if action.endswith('turn_on') else 'off'
            else:
                raise AssertionError(step)

    def run(self, manual=False, trigger=None):
        self.calls = []
        context = dict(states=lambda entity: self.states.get(entity, 'unknown'),
                       is_state=lambda entity, state: self.states.get(entity) == state)
        if manual:
            context['trigger'] = {'id': 'manual'}
        elif trigger is not None:
            context['trigger'] = trigger
        self.execute(BLUEPRINT['actions'], context)

    def relay_change(self, new_state, user_id=None, parent_id=None,
                     context_id='new-context', previous_context_id='old-context'):
        old_state = self.states['switch.fan']
        self.states['switch.fan'] = new_state
        self.run(trigger=dict(
            id='relay_state', platform='state',
            from_state=dict(state=old_state, context=dict(id=previous_context_id)),
            to_state=dict(state=new_state, context=dict(
                user_id=user_id, parent_id=parent_id, id=context_id))))


class BlueprintTests(unittest.TestCase):
    def test_ui_on_starts_timer_and_ui_off_cancels(self):
        c = Controller()
        c.relay_change('on', user_id='user')
        self.assertEqual(c.duration, 600)
        self.assertEqual(c.states['timer.manual'], 'active')
        self.assertEqual(c.states['switch.fan'], 'on')
        self.assertEqual(c.calls, [('timer.start', 'timer.manual')])
        c.relay_change('off', user_id='user')
        self.assertEqual(c.states['timer.manual'], 'idle')
        self.assertEqual(c.states['switch.fan'], 'off')
        self.assertEqual(c.calls, [('timer.cancel', 'timer.manual')])

    def test_ui_off_keeps_humidity_demand(self):
        c = Controller('75', 'on', 'active', 'on')
        c.relay_change('off', user_id='user')
        self.assertEqual(c.states['timer.manual'], 'idle')
        self.assertEqual(c.states['input_boolean.demand'], 'on')
        self.assertEqual(c.states['switch.fan'], 'on')
        self.assertNotIn(('timer.start', 'timer.manual'), c.calls)
        # Controller's resulting ON feedback must not restart the timer.
        c.relay_change('on', parent_id='controller')
        self.assertEqual(c.states['timer.manual'], 'idle')

    def test_ui_on_with_unknown_humidity_and_configured_duration(self):
        c = Controller('unavailable')
        c.inputs['manual_minutes'] = 7
        c.relay_change('on', user_id='user')
        self.assertEqual(c.duration, 420)
        self.assertEqual(c.states['switch.fan'], 'on')

    def test_automation_on_never_starts_manual_timer(self):
        for user, parent in [(None, None), (None, 'automation'), ('user', 'automation')]:
            c = Controller('75', 'on')
            c.relay_change('on', user_id=user, parent_id=parent)
            self.assertEqual(c.states['timer.manual'], 'idle')
            self.assertNotIn(('timer.start', 'timer.manual'), c.calls)

    def test_non_ui_off_does_not_cancel_manual_demand(self):
        c = Controller(timer='active', relay='on')
        c.relay_change('off', parent_id='automation')
        self.assertEqual(c.states['timer.manual'], 'active')
        self.assertEqual(c.states['switch.fan'], 'on')

    def test_restore_and_reused_user_context_are_not_commands(self):
        for old in ['unknown', 'unavailable']:
            c = Controller(relay=old)
            c.relay_change('on', user_id='user')
            self.assertEqual(c.states['timer.manual'], 'idle')
        c = Controller()
        c.relay_change('on', user_id='user', context_id='same', previous_context_id='same')
        self.assertEqual(c.states['timer.manual'], 'idle')

    def test_ui_state_change_then_periodic_and_expiry_do_not_loop(self):
        c = Controller()
        c.relay_change('on', user_id='user')
        c.run(trigger={'id': 'reconcile'})
        self.assertEqual(c.calls, [])
        c.states['timer.manual'] = 'idle'
        c.run(trigger={'id': 'reconcile'})
        self.assertEqual(c.states['switch.fan'], 'off')
        c.run(trigger={'id': 'relay_state', 'from_state': dict(
            state='on', context=dict(id='old')), 'to_state': dict(
            state='off', context=dict(id='new', user_id=None, parent_id='controller'))})
        self.assertEqual(c.calls, [])

    def test_ui_off_cancels_paused_timer(self):
        c = Controller('75', 'on', 'paused', 'on')
        c.relay_change('off', user_id='user')
        self.assertIn(('timer.cancel', 'timer.manual'), c.calls)

    def test_relay_trigger_wiring(self):
        relay_triggers = [t for t in BLUEPRINT['triggers']
                          if t.get('entity_id') == ('input', 'fan_entity')]
        self.assertEqual(len(relay_triggers), 1)
        self.assertEqual(relay_triggers[0]['id'], 'relay_state')

    def test_humidity_timer_matrix(self):
        for humidity in ['50', '57.9', '58', '59', '60', '60.1', '75',
                         'unknown', 'unavailable', 'bad', '-1', '101', 'nan', 'inf']:
            for latch in ['on', 'off']:
                for timer in ['active', 'idle']:
                    with self.subTest(humidity=humidity, latch=latch, timer=timer):
                        c = Controller(humidity, latch, timer)
                        c.run()
                        try:
                            h = float(humidity)
                        except ValueError:
                            h = float('nan')
                        demand = h > 60 if 0 <= h <= 100 and (h > 60 or h < 58) else latch == 'on'
                        self.assertEqual(c.states['switch.fan'], 'on' if demand or timer == 'active' else 'off')
                        c.run()
                        self.assertEqual(c.calls, [])  # Stable reconciliation is idempotent.

    def test_manual_restart_and_sensor_outage(self):
        c = Controller('unavailable')
        for _ in range(2):
            c.run(manual=True)
            self.assertEqual(c.duration, 600)
            self.assertEqual(c.states['switch.fan'], 'on')
            self.assertEqual(sum(a == 'timer.start' for a, _ in c.calls), 1)

    def test_overlapping_demands(self):
        c = Controller('75', 'on', relay='on')
        c.run(manual=True)
        self.assertNotIn(('homeassistant.turn_off', 'switch.fan'), c.calls)
        c.states['timer.manual'] = 'idle'
        c.run()
        self.assertEqual(c.states['switch.fan'], 'on')
        c.states['sensor.rh'] = '50'
        c.states['timer.manual'] = 'active'
        c.run()
        self.assertEqual(c.states['switch.fan'], 'on')
        c.states['timer.manual'] = 'idle'
        c.run()
        self.assertEqual(c.states['switch.fan'], 'off')

    def test_humidity_output_does_not_start_manual_timer(self):
        c = Controller('75')
        c.run()
        c.run()  # Subsequent relay-state reconciliation.
        self.assertEqual(c.states['timer.manual'], 'idle')
        self.assertEqual(c.states['switch.fan'], 'on')
        c.run(manual=True)
        self.assertEqual(c.states['timer.manual'], 'active')
        self.assertNotIn(('homeassistant.turn_off', 'switch.fan'), c.calls)

    def test_unknown_helpers_and_relay_recovery(self):
        for timer, latch in [('unknown', 'off'), ('idle', 'unavailable')]:
            c = Controller('unknown', latch, timer, 'on')
            c.run()
            self.assertEqual(c.states['switch.fan'], 'on')
        c = Controller('75', 'on', relay='unavailable')
        c.run()
        self.assertEqual(c.calls, [])
        c.states['switch.fan'] = 'off'
        c.run()
        self.assertEqual(c.states['switch.fan'], 'on')

    def test_bad_thresholds_and_run_actions(self):
        c = Controller()
        c.run()
        self.assertEqual(c.calls, [])
        c.inputs['humidity_off'] = 60
        with self.assertRaises(ValueError):
            c.run(manual=True)
        self.assertEqual(c.calls, [])

    def test_example_yaml(self):
        for path in (ROOT / 'examples').glob('bathroom_fan*.yaml'):
            self.assertTrue(yaml.safe_load(path.read_text()))


if __name__ == '__main__':
    unittest.main()
