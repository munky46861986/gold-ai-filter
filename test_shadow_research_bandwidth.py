import copy
import json
import random
import unittest
from unittest.mock import patch
import shadow_research_pg as pg


def apply_delta(old, delta):
    result = copy.deepcopy(old)
    for k in delta['remove']:
        result.pop(k, None)
    result.update(copy.deepcopy(delta['set']))
    for k, changes in delta['merge'].items():
        for removed in changes['remove']:
            result[k].pop(removed, None)
        result[k].update(copy.deepcopy(changes['set']))
    return result


class FakeDB:
    def __init__(self):
        self.rows = {}
        self.tick = 0
        self.fail_commit = False
        self.commands = []

    def connect(self):
        self.tick += 1
        return Connection(self)


class Connection:
    def __init__(self, db):
        self.db = db
        self.rows = copy.deepcopy(db.rows)
        self.stamp = db.tick
        self.savepoint = None

    def cursor(self):
        return Cursor(self)

    def commit(self):
        if self.db.fail_commit:
            raise OSError('simulated failed commit')
        self.db.rows = self.rows

    def close(self):
        pass


class Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.result = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, args=()):
        c = self.conn
        c.db.commands.append(sql)
        self.result = []
        if sql == pg.FULL_UPSERT:
            kind, day, payload = args
            for period in ('LATEST', day):
                c.rows[kind, period] = (c.stamp, json.loads(payload))
                self.result.append((period, c.stamp))
        elif sql == pg.PATCH_UPDATE:
            raw, kind, day, old_stamp = args
            delta = json.loads(raw)
            for period in ('LATEST', day):
                row = c.rows.get((kind, period))
                if row and row[0] == old_stamp:
                    c.rows[kind, period] = (c.stamp, apply_delta(row[1], delta))
                    self.result.append((period, c.stamp))
        elif sql == 'SAVEPOINT research_patch':
            c.savepoint = copy.deepcopy(c.rows)
        elif sql == 'ROLLBACK TO SAVEPOINT research_patch':
            c.rows = c.savepoint
        elif sql == 'RELEASE SAVEPOINT research_patch':
            c.savepoint = None
        else:
            raise AssertionError(sql)

    def fetchall(self):
        return self.result


def representative():
    return {
        'version': '48.7-LAB-ONLY',
        'trades': {f't{i}': {'status': 'TP', 'detail': 'x' * 2550} for i in range(658)},
        'days': {f'd{i}': {'detail': 'd' * 10000} for i in range(26)},
        'QRS_minutes': {'XAUUSD': [[i, 3500.01] for i in range(4300)]},
        'zra_v1': {'day': 'old', 'trades': []},
        'z1_variants_v1': {'books': {'ORIGINAL': []}, 'days': {}}
    }


class DeltaTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.store = pg.ResearchSnapshotStore(dsn='fake')
        self.store._connect = self.db.connect
        self.day = '2026-12-30'
        self.state = representative()

    def save(self, data, day=None, kind='V487'):
        return self.store._save_batch({kind: (pg._encode(data), day or self.day)})

    def verify_pair(self, expected, day=None, kind='V487'):
        for period in ('LATEST', day or self.day):
            self.assertEqual(self.db.rows[kind, period][1], expected)

    def test_roundtrip_types_and_removals(self):
        old = {'t': {'a': {'b': True}, 'del': 1, 'keep': None}, 'root': 1, 'x': [True]}
        new = {'t': {'a': {'b': 1}, 'keep': None, 'new': [1, False]}, 'x': [1], 'z': {}}
        delta = pg._snapshot_patch(old, new)
        self.assertEqual(pg._encode(apply_delta(old, delta)), pg._encode(new))
        self.assertIn('a', delta['merge']['t']['set'])

    def test_first_full_then_delta(self):
        self.assertTrue(self.save(self.state))
        new = copy.deepcopy(self.state)
        new['trades']['t0']['status'] = 'SL'
        new['trades'].pop('t1')
        new['z1_variants_v1']['books']['ORIGINAL'].append({'exit': 3})
        new['QRS_minutes']['XAUUSD'].append([4300, 3501])
        self.assertTrue(self.save(new))
        self.verify_pair(new)
        b = self.store.status()['bandwidth_optimization']
        self.assertEqual((b['full_saves'], b['delta_saves']), (1, 1))
        self.assertLess(b['payload_bytes_sent_committed_batches'], b['legacy_payload_bytes_equivalent'] * .30)

    def test_day_rollover_preserves_history(self):
        self.assertTrue(self.save(self.state))
        new = copy.deepcopy(self.state)
        new['days']['tomorrow'] = {'n': 1}
        self.assertTrue(self.save(new, '2026-12-31'))
        self.verify_pair(new, '2026-12-31')
        self.assertEqual(self.db.rows['V487', self.day][1], self.state)

    def test_partial_conflict_rolls_back_before_full(self):
        self.assertTrue(self.save(self.state))
        self.db.rows['V487', 'LATEST'] = (9999, {'other_writer': True})
        new = copy.deepcopy(self.state)
        new['trades']['t0']['status'] = 'SL'
        self.assertTrue(self.save(new))
        self.verify_pair(new)
        self.assertIn('ROLLBACK TO SAVEPOINT research_patch', self.db.commands)
        self.assertEqual(self.store.status()['bandwidth_optimization']['delta_conflicts'], 1)

    def test_failed_commit_keeps_baseline_and_requeues(self):
        self.assertTrue(self.save(self.state))
        old = self.store._baseline['V487']
        new = copy.deepcopy(self.state)
        new['trades']['t0']['status'] = 'SL'
        self.db.fail_commit = True
        self.assertFalse(self.save(new))
        self.verify_pair(self.state)
        self.assertEqual(self.store._baseline['V487'], old)
        self.assertEqual(self.store.status()['failed_save_kinds'], ['V487'])
        self.assertEqual(json.loads(self.store._pending['V487'][0]), new)
        self.db.fail_commit = False
        self.assertTrue(self.save(new))
        self.verify_pair(new)
        self.assertEqual(self.store.status()['failed_save_kinds'], [])

    def test_large_change_uses_full_and_kinds_independent(self):
        self.assertTrue(self.save(self.state))
        replacement = {'trades': {str(i): 'new' * 900 for i in range(658)}}
        self.assertTrue(self.save(replacement))
        self.verify_pair(replacement)
        self.assertEqual(self.store.status()['bandwidth_optimization']['full_saves'], 2)
        self.assertTrue(self.save({'other': 1}, kind='V48'))
        self.verify_pair({'other': 1}, kind='V48')
        self.verify_pair(replacement)

    def test_randomized_equivalence(self):
        rng = random.Random(42)
        for _ in range(100):
            old = {'map': {str(i): rng.choice([None, True, 1, [1, 2], {'x': 1}]) for i in range(15)}, 'array': [True]}
            new = {'map': {str(i): rng.choice([None, False, 0, [1, 2, 3], {'x': 2}]) for i in range(5, 20)}, 'array': [1]}
            self.assertEqual(apply_delta(old, pg._snapshot_patch(old, new)), new)
            self.assertEqual(type(apply_delta(old, pg._snapshot_patch(old, new))['array'][0]), int)

    def test_no_change_keeps_durable_pair(self):
        self.assertTrue(self.save(self.state))
        self.assertTrue(self.save(self.state))
        self.verify_pair(self.state)
        self.assertEqual(self.store.status()['bandwidth_optimization']['delta_saves'], 1)


if __name__ == '__main__':
    unittest.main()

