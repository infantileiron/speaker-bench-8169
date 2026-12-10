from unittest import TestCase

from app.domain.contracts import POLICY, Q, RECORDS
from app.domain.engine import evaluate
from app.domain.workflow import apply


C = {'actor':'demo-viewer','role':'viewer','revision':1,'generation':1}
STOP = {'speaker':'SP-01','revision':1,'notice':'CN-9'}


def merge(records, output):
    rows = {r['id']:r for r in records}
    rows.update((r['id'],r) for r in output['changes'])
    return list(rows.values())


class SpeakerTests(TestCase):
    def test_maximum_audience_coverage_prefers_complementary_experts(self):
        slate = evaluate(Q, RECORDS, POLICY, C)
        self.assertEqual([r['id'] for r in slate['items']], ['SP-01','SP-02'])
        self.assertEqual(slate['coverage_bps'], 9125)

    def test_consent_withdrawal_recovers_best_available_replacement(self):
        cancelled = apply('withdraw_consent', STOP, RECORDS, POLICY, C)
        slate = evaluate(Q, merge(RECORDS,cancelled), POLICY, C)
        self.assertEqual(slate['items'][0]['id'], 'SP-03')
        self.assertEqual(slate['excluded']['授权已撤销'], 1)

    def test_budget_caps_total_panel_cost(self):
        self.assertEqual([r['id'] for r in evaluate(dict(Q,budget_cents=1000), RECORDS, POLICY, C)['items']], ['SP-02'])

    def test_overlap_blocks_confirmed_speakers_but_adjacent_does_not(self):
        slate = evaluate(Q,RECORDS,POLICY,C)
        file = {'invite':'IV-2','panel_request':Q,'proof':slate['proof']}
        rows = merge(RECORDS,apply('invite_panel',file,RECORDS,POLICY,C))
        found = evaluate(Q,rows,POLICY,C)
        self.assertNotIn('SP-01',[r['id'] for r in found['items']])
        self.assertEqual(evaluate(dict(Q,start=840,end=846),rows,POLICY,C)['items'][0]['id'],'SP-01')

    def test_old_proof_rejected_after_permission_change(self):
        slate = evaluate(Q,RECORDS,POLICY,C)
        rows = merge(RECORDS,apply('withdraw_consent',STOP,RECORDS,POLICY,C))
        with self.assertRaisesRegex(ValueError,'已变化'):
            apply('invite_panel',{'invite':'IV-2','panel_request':Q,'proof':slate['proof']},rows,POLICY,C)

    def test_panel_window_and_vote_quorum_are_distinct(self):
        self.assertEqual(evaluate(dict(Q,start=899,end=901), RECORDS,POLICY,C)['items'],[])
        below = [dict(RECORDS[0],votes={'methods':3}),*RECORDS[1:]]
        with self.assertRaisesRegex(ValueError,'票数不足'):
            evaluate(Q,below,POLICY,C)

    def test_repeated_withdrawal_rejected(self):
        rows=merge(RECORDS,apply('withdraw_consent',STOP,RECORDS,POLICY,C))
        with self.assertRaisesRegex(ValueError,'授权已变化'):
            apply('withdraw_consent',dict(STOP,revision=2),rows,POLICY,C)

    def test_matcher_does_not_accept_boolean_seat_count(self):
        with self.assertRaises(ValueError):
            evaluate(dict(Q,seats=True),RECORDS,POLICY,C)
