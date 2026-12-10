from collections import Counter

from .coverage import choose, code, contribution, digest, integer, score, vote_weights


def evaluate(query, records, policy, context):
    name = code(query.get('panel'), '场次')
    topic = code(query.get('text'), '会议主题')
    start = integer(query.get('start'), '开始分钟')
    end = integer(query.get('end'), '结束分钟', start + 1, start + policy['max_minutes'])
    seats = integer(query.get('seats'), '席位数', 1, 5)
    budget = integer(query.get('budget_cents'), '邀约预算分', 1)
    panel = next((row for row in records if row.get('kind') == 'panel' and row['id'] == name and row['topic'] == topic), None)
    if panel is None or not panel['first'] <= start < end <= panel['last']:
        return {'items': [], 'state': '未找到该主题时段'}
    votes = vote_weights(panel['votes'], policy['minimum_votes'])
    cutoff = integer(policy['max_candidates'], '候选上限', 1, 20)
    reserved = {code for row in records if row.get('kind') == 'invitation' and start < row['end'] and row['start'] < end
                for code in row['speakers']}
    candidates, reasons = [], Counter()
    for row in records:
        if row.get('kind') != 'speaker' or topic not in row['tags']:
            continue
        if not row['consent']:
            reasons['授权已撤销'] += 1
        elif row['id'] in reserved or not any(first <= start and end <= last for first, last in row['windows']):
            reasons['时段不可邀'] += 1
        elif contribution(row, votes) > 0:
            candidates.append(row)
    if len(candidates) > cutoff:
        raise ValueError('专题候选超出可复核数量，请收窄主题')
    selected = choose(candidates, votes, budget, seats, integer(policy['organization_limit'], '单组织人数', 1, 5))
    items = [{'id':row['id'], 'title':row['title'], 'org':row['org'], 'revision':row['revision'],
              'weighted_interest':contribution(row,votes), 'fee_cents':row['fee']} for row in selected]
    coverage = score(selected, votes) if selected else 0
    return {'items':items, 'coverage_bps':100 * coverage // sum(votes.values()), 'excluded':dict(reasons),
            'panel_revision':panel['revision'], 'proof':digest(panel,start,end,selected)}
