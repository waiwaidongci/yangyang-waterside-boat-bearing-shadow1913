from concurrent.futures import ThreadPoolExecutor
import time
import unittest

from service.domain import strategy
from service.errors import ServiceError
from tests.test_operator import OperatorSetup


class LotBookSetup(OperatorSetup):
    def setUp(self):
        self.start()
        self.prepare()
        self.feed()
        for receipt, floor in (('alarm-a', 25), ('alarm-b', 25), ('quiet-c', 100000), ('quiet-d', 100000)):
            self.search(receipt, floor)

    def search(self, receipt, floor, **overrides):
        return self.invoke('decide', {**self.request, 'receipt': receipt, 'at': 111,
                                      'floor': floor, **overrides})

    def seal(self, **overrides):
        receipts = ['alarm-a', 'alarm-b', 'quiet-c', 'quiet-d']
        pairs = [[first, second] for index, first in enumerate(receipts) for second in receipts[index + 1:]]
        data = {'shift': 'shift-1', 'receipts': receipts, 'pairs': pairs, 'lots': 4, 'wishes': []}
        return self.invoke('seal-shift-lots', {**data, **overrides})

    def missed(self, receipt='quiet-c', **overrides):
        data = {'receipt': receipt, 'event': 'teardown-' + receipt, 'at': 112, 'received': 113,
                'label': strategy.LABELS[1], 'order': 'lateral', 'rpm': 1550}
        return self.invoke('feedback', {**data, **overrides})


class LotBookTests(LotBookSetup, unittest.TestCase):
    def test_silent_receipts_are_selected_and_queryable(self):
        self.assertIsNone(self.search('quiet-e', 100000)['selected'])
        review = self.invoke('read-decision-receipt', {'receipt': 'quiet-e'})
        self.assertIsNone(review['receipt']['selected'])

    def test_book_is_balanced_and_every_lot_is_an_allowed_pair(self):
        book = self.seal()
        self.assertFalse(book['reused'])
        self.assertEqual((book['scope'], book['epoch']), (self.request['scope'], 1))
        appearances = {}
        for lot in book['lots']:
            self.assertEqual(len(lot['receipts']), 2)
            self.assertIn(sorted(lot['receipts']), [['alarm-a', 'alarm-b'], ['alarm-a', 'quiet-c'],
                                                    ['alarm-a', 'quiet-d'], ['alarm-b', 'quiet-c'],
                                                    ['alarm-b', 'quiet-d'], ['quiet-c', 'quiet-d']])
            for receipt in lot['receipts']:
                appearances[receipt] = appearances.get(receipt, 0) + 1
        self.assertEqual(set(appearances.values()), {2})
        self.assertEqual(len(book['lots']), 4)

    def test_competing_wishes_are_balanced_over_the_same_receipt(self):
        wishes = [{'pair': ['alarm-a', 'alarm-b'], 'count': 2},
                  {'pair': ['alarm-a', 'quiet-c'], 'count': 2}]
        book = self.seal(wishes=wishes)
        lots = [lot['receipts'] for lot in book['lots']]
        self.assertEqual(lots, [['alarm-a', 'alarm-b'], ['alarm-a', 'quiet-c'],
                                ['alarm-b', 'quiet-d'], ['quiet-c', 'quiet-d']])
        self.assertEqual(book['wishes'], [{'pair': ['alarm-a', 'alarm-b'], 'count': 2, 'granted': 1},
                                          {'pair': ['alarm-a', 'quiet-c'], 'count': 2, 'granted': 1}])

    def test_book_fulfills_both_wishes_when_one_can(self):
        wishes = [{'pair': ['alarm-a', 'alarm-b'], 'count': 2},
                  {'pair': ['quiet-c', 'quiet-d'], 'count': 2}]
        book = self.seal(wishes=wishes)
        self.assertEqual([lot['receipts'] for lot in book['lots']],
                         [['alarm-a', 'alarm-b'], ['alarm-a', 'alarm-b'],
                          ['quiet-c', 'quiet-d'], ['quiet-c', 'quiet-d']])
        self.assertEqual([wish['granted'] for wish in book['wishes']], [2, 2])

    def test_unarrangeable_shift_is_reported(self):
        with self.assertRaises(ServiceError) as raised:
            self.seal(lots=3)
        self.assertEqual(raised.exception.code, 'shift_not_arrangeable')
        with self.assertRaises(ServiceError) as raised:
            self.seal(shift='shift-2', pairs=[['alarm-a', 'alarm-b']])
        self.assertEqual(raised.exception.code, 'shift_not_arrangeable')

    def test_receipts_must_share_one_scope_and_epoch(self):
        self.feed(scope='other-dock')
        self.search('other-1', 25, scope='other-dock')
        with self.assertRaises(ServiceError) as raised:
            self.seal(receipts=['alarm-a', 'other-1'], pairs=[['alarm-a', 'other-1']])
        self.assertEqual(raised.exception.code, 'mixed_shift_receipts')
        with self.assertRaises(ServiceError) as raised:
            self.seal(receipts=['alarm-a', 'missing-1'], pairs=[['alarm-a', 'missing-1']])
        self.assertEqual(raised.exception.code, 'unknown_receipt')

    def test_seal_is_idempotent_and_rejects_changes(self):
        first = self.seal()
        again = self.seal()
        self.assertTrue(again['reused'])
        self.assertEqual({key: value for key, value in again.items() if key != 'reused'},
                         {key: value for key, value in first.items() if key != 'reused'})
        with self.assertRaises(ServiceError) as raised:
            self.seal(lots=8)
        self.assertEqual(raised.exception.code, 'shift_sealed')

    def test_seal_input_validation(self):
        for overrides, message in [
                ({'receipts': ['alarm-a'] * 2}, 'receipts must not repeat'),
                ({'receipts': ['alarm-a']}, 'receipts must list 2-8 receipts'),
                ({'pairs': [['alarm-a', 'alarm-a']]}, 'two different receipts'),
                ({'pairs': [['alarm-a', 'alarm-b'], ['alarm-b', 'alarm-a']]}, 'pairs must not repeat'),
                ({'pairs': [['alarm-a', 'other-1']]}, 'outside the shift'),
                ({'wishes': [{'pair': ['alarm-a', 'alarm-b'], 'count': 1}] * 3}, 'at most two'),
                ({'wishes': [{'pair': ['alarm-a', 'alarm-b'], 'count': 5}]}, 'count'),
                ({'wishes': [{'pair': ['alarm-a', 'alarm-b'], 'count': 1}],
                  'pairs': [['alarm-a', 'quiet-c'], ['alarm-b', 'quiet-d']]}, 'must be allowed')]:
            with self.assertRaises(ServiceError) as raised:
                self.seal(shift='shift-x', **overrides)
            self.assertEqual(raised.exception.status, 422, message)

    def test_sealed_book_reads_are_consistent_and_fast(self):
        sealed = self.seal()
        readings, durations = [], []
        for _ in range(20):
            started = time.perf_counter()
            readings.append(self.invoke('read-shift-lots', {'shift': 'shift-1'}))
            durations.append(time.perf_counter() - started)
        for reading in readings:
            self.assertEqual(reading, {key: value for key, value in sealed.items() if key != 'reused'})
        self.assertGreaterEqual(sum(duration <= 0.08 for duration in durations), 19)

    def test_draw_is_idempotent_per_shift(self):
        self.seal()
        drawn = self.invoke('draw-shift-lot', {'shift': 'shift-1', 'lot': 2})
        self.assertFalse(drawn['reused'])
        self.assertEqual(drawn['receipts'], ['alarm-a', 'alarm-b'])
        retry = self.invoke('draw-shift-lot', {'shift': 'shift-1', 'lot': 2})
        self.assertTrue(retry['reused'])
        self.assertEqual(retry['receipts'], drawn['receipts'])
        with self.assertRaises(ServiceError) as raised:
            self.invoke('draw-shift-lot', {'shift': 'shift-1', 'lot': 3})
        self.assertEqual(raised.exception.code, 'draw_clash')
        with self.assertRaises(ServiceError) as raised:
            self.invoke('draw-shift-lot', {'shift': 'shift-1', 'lot': 5})
        self.assertEqual(raised.exception.status, 422)
        with self.assertRaises(ServiceError) as raised:
            self.invoke('draw-shift-lot', {'shift': 'shift-x', 'lot': 1})
        self.assertEqual(raised.exception.code, 'unknown_shift')

    def test_only_drawn_silent_receipts_can_register_a_missed_alarm(self):
        self.seal(pairs=[['alarm-a', 'quiet-c'], ['alarm-b', 'quiet-d']], lots=2)
        drawn = self.invoke('draw-shift-lot', {'shift': 'shift-1', 'lot': 1})
        self.assertEqual(drawn['receipts'], ['alarm-a', 'quiet-c'])
        with self.assertRaises(ServiceError) as raised:
            self.missed(receipt='quiet-d')
        self.assertEqual(raised.exception.code, 'unexposed_receipt')
        with self.assertRaises(ServiceError) as raised:
            self.missed(label=strategy.LABELS[0])
        self.assertEqual(raised.exception.code, 'unexposed_receipt')
        with self.assertRaises(ServiceError) as raised:
            self.invoke('feedback', {'receipt': 'quiet-c', 'event': 'teardown-quiet-c', 'at': 112,
                                     'received': 113, 'label': strategy.LABELS[1]})
        self.assertEqual(raised.exception.status, 422)
        result = self.missed()
        self.assertTrue(result['recorded'])
        self.assertIsNone(result['item'])

    def test_missed_alarm_uses_the_original_review_window(self):
        self.seal(pairs=[['alarm-a', 'quiet-c'], ['alarm-b', 'quiet-d']], lots=2)
        self.invoke('draw-shift-lot', {'shift': 'shift-1', 'lot': 1})
        with self.assertRaises(ServiceError) as raised:
            self.missed(at=111 + strategy.WINDOW, received=111 + strategy.WINDOW)
        self.assertEqual(raised.exception.code, 'window_closed')

    def test_review_records_show_the_disassembly_result(self):
        self.seal(pairs=[['alarm-a', 'quiet-c'], ['alarm-b', 'quiet-d']], lots=2)
        self.invoke('draw-shift-lot', {'shift': 'shift-1', 'lot': 1})
        self.missed()
        items = self.invoke('sample-outcomes', {'scope': self.request['scope'], 'epoch': 1, 'at': 114})['items']
        by_receipt = {item['receipt']: item for item in items}
        self.assertIn('quiet-c', by_receipt)
        self.assertNotIn('quiet-d', by_receipt)
        entry = by_receipt['quiet-c']
        self.assertEqual((entry['label'], entry['state'], entry['missed_order'], entry['rpm']),
                         (strategy.LABELS[1], 'labeled', 'lateral', 1550))
        timeline = self.invoke('read-feedback-timeline', {'receipt': 'quiet-c'})['timeline']
        self.assertEqual((timeline['label'], timeline['missed_order'], timeline['rpm']),
                         (strategy.LABELS[1], 'lateral', 1550))
        review = self.invoke('read-decision-receipt', {'receipt': 'quiet-c'})
        self.assertIsNone(review['receipt']['selected'])


class MissedAlarmGateTests(LotBookSetup, unittest.TestCase):
    def stage_second_edition(self):
        self.invoke('stage', {**self.stage, 'name': 'second-edition'})

    def mirror(self, receipt, wanted, at=120):
        return self.invoke('mirror-search-query', {'scope': self.request['scope'], 'at': at,
                                                   'receipt': receipt, 'shaft': 'stern', 'wanted': wanted,
                                                   'rpm': 1550, 'floor': 25, 'edition': 2})

    def publish(self, at=121):
        return self.invoke('publish', {'edition': 2, 'epoch': 1, 'at': at})

    def prepare_drawn_miss(self):
        self.seal(pairs=[['alarm-a', 'quiet-c'], ['alarm-b', 'quiet-d']], lots=2)
        self.invoke('draw-shift-lot', {'shift': 'shift-1', 'lot': 1})

    def test_missed_alarm_gates_the_next_edition_switch(self):
        self.prepare_drawn_miss()
        self.stage_second_edition()
        old = self.mirror('mirror-old', ['axial'], at=112)
        self.assertEqual(old['reported'], ['axial'])
        self.missed(at=113, received=114)
        with self.assertRaises(ServiceError) as raised:
            self.publish()
        self.assertEqual(raised.exception.code, 'missed_alarm_unverified')
        covered = self.mirror('mirror-cover', ['axial', 'lateral'])
        self.assertEqual(covered['reported'], ['axial', 'lateral'])
        self.assertEqual(self.publish(), {'edition': 2, 'epoch': 2, 'changed': True})
        history = self.invoke('edition-history', {})
        self.assertEqual(history['history'][0]['epoch'], 2)

    def test_original_coverage_conditions_still_apply(self):
        self.prepare_drawn_miss()
        self.stage_second_edition()
        self.missed()
        with self.assertRaises(ServiceError) as raised:
            self.publish()
        self.assertEqual(raised.exception.code, 'insufficient_shadow_evidence')

    def test_switch_first_then_late_registration_stands(self):
        self.prepare_drawn_miss()
        self.stage_second_edition()
        self.mirror('mirror-early', ['axial'])
        self.assertEqual(self.publish(), {'edition': 2, 'epoch': 2, 'changed': True})
        self.assertTrue(self.missed()['recorded'])
        active = self.invoke('activation-at', {'at': 130})
        self.assertEqual(active['transition']['epoch'], 2)

    def test_registration_and_switch_race_settles_in_one_order(self):
        self.prepare_drawn_miss()
        self.stage_second_edition()
        self.mirror('mirror-race', ['axial'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda call: call(), [
                lambda: self._attempt(self.missed),
                lambda: self._attempt(self.publish)]))
        registered, published = outcomes
        self.assertEqual(registered['recorded'], True)
        if published['changed']:
            self.assertEqual(published['epoch'], 2)
        else:
            self.assertEqual(published['code'], 'missed_alarm_unverified')

    def _attempt(self, call):
        try:
            return call()
        except ServiceError as exc:
            return {'changed': False, 'recorded': False, 'code': exc.code}
