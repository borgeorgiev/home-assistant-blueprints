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
                else:
                    self.states[entity] = 'on' if action.endswith('turn_on') else 'off'
            else:
                raise AssertionError(step)

    def run(self, manual=False):
        self.calls = []
        context = dict(states=lambda entity: self.states.get(entity, 'unknown'),
                       is_state=lambda entity, state: self.states.get(entity) == state)
        if manual:
            context['trigger'] = {'id': 'manual'}
        self.execute(BLUEPRINT['actions'], context)


class BlueprintTests(unittest.TestCase):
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
