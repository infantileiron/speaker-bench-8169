from .coverage import code, integer
from .engine import evaluate


def withdraw(payload, records):
    speaker = code(payload.get('speaker'), '嘉宾')
    row = next((row for row in records if row.get('kind') == 'speaker' and row['id'] == speaker), None)
    revision = integer(payload.get('revision'), '授权版号', 1)
    receipt = code(payload.get('notice'), '撤销回执')
    if row is None or not row['consent'] or row['revision'] != revision:
        raise ValueError('嘉宾授权已变化')
    if any(row.get('notice') == receipt for row in records):
        raise ValueError('回执号已登记')
    impacted = [row['id'] for row in records if row.get('kind') == 'invitation' and speaker in row['speakers']]
    updated = dict(row, consent=False, revision=revision + 1, notice=receipt)
    return {'changes':[updated], 'response':{'speaker':speaker, 'review':sorted(impacted), 'revision':updated['revision']}}


def invite(payload, records, policy, context):
    notice = code(payload.get('invite'), '邀约单')
    if any(row['id'] == notice for row in records):
        raise ValueError('邀约单已使用')
    query = payload.get('panel_request')
    if not isinstance(query, dict):
        raise ValueError('邀约需要当前场次和预算')
    shortlist = evaluate(query,records,policy,context)
    if not shortlist['items'] or payload.get('proof') != shortlist.get('proof'):
        raise ValueError('组合授权、排期或主题已变化')
    people = {row['id']:row['revision'] for row in shortlist['items']}
    record = {'id':notice,'kind':'invitation','panel':query['panel'],'start':query['start'],'end':query['end'],
              'speakers':people,'actor':context['actor'],'panel_revision':shortlist['panel_revision']}
    return {'changes':[record], 'response':{'invite':notice,'speakers':people,'coverage_bps':shortlist['coverage_bps']}}


def apply(command, payload, records, policy, context):
    if command == 'withdraw_consent':
        return withdraw(payload,records)
    if command == 'invite_panel':
        return invite(payload,records,policy,context)
    raise ValueError('未知嘉宾邀约操作')
