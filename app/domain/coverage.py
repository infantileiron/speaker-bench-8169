from itertools import combinations
import hashlib
import json
import re


KEY = re.compile(r'[^\W_][\w-]{0,49}\Z', re.ASCII)


def code(value, label):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError(f'{label}编号格式无效')
    return value


def integer(value, label, low=0, high=1_000_000):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{label}应在 {low} 至 {high} 之间')
    return value


def vote_weights(value, minimum):
    if not isinstance(value, dict) or not 1 <= len(value) <= 12:
        raise ValueError('需要包含 1 至 12 个主题的观众投票')
    votes = {code(key, '主题'): integer(count, '票数', 0, 10000) for key, count in value.items()}
    if sum(votes.values()) < minimum:
        raise ValueError('有效观众票数不足')
    return votes


def contribution(row, votes):
    return sum(votes[tag] * row['topics'].get(tag, 0) for tag in votes)


def score(rows, votes):
    return sum(max(row['topics'].get(tag, 0) for row in rows) * count for tag, count in votes.items())


def choose(candidates, weights, budget, limit, organization_limit):
    winner, best = (), None
    contenders = sorted(candidates, key=lambda row: (-contribution(row, weights), row['fee'], row['id']))
    for size in range(1, min(len(contenders), limit) + 1):
        for rows in combinations(contenders, size):
            price = sum(row['fee'] for row in rows)
            if price > budget:
                continue
            businesses = [row['org'] for row in rows]
            if any(businesses.count(company) > organization_limit for company in set(businesses)):
                continue
            merit = (-score(rows, weights), -size, price, tuple(row['id'] for row in rows))
            if best is None or merit < best:
                winner, best = rows, merit
    return winner


def digest(panel, start, end, slate):
    evidence = [panel['id'], panel['revision'], start, end, [(row['id'], row['revision']) for row in slate]]
    return hashlib.sha256(json.dumps(evidence, separators=(',', ':')).encode()).hexdigest()
