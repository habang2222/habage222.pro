"""Rules for the site's two-player card, route and number games."""
from collections import deque
from secrets import SystemRandom


VARIANTS = {'color-rush': 0, 'route-race': 7, 'number-meld': 0}
COLORS = ('coral', 'gold', 'jade', 'indigo')
RANDOM = SystemRandom()


def start(mode):
    state = dict(turn=0, result=None, variant=mode)
    if mode == 'route-race':
        return state | dict(pawns=[3, 45], walls=[], barriers=[6, 6])
    if mode == 'color-rush':
        deck = [[color, str(rank)] for color in COLORS for rank in range(8) for _ in range(2)]
        deck += [[color, '+2'] for color in COLORS] + [[None, '*'] for _ in range(4)]
        card = deck.pop(RANDOM.randrange(64))
        state.update(discard=[card], color=card[0])
        amount = 7
    else:
        deck = [[color, rank] for color in COLORS for rank in range(1, 13) for _ in range(2)]
        state.update(groups=[], opened=[False, False], passes=0)
        amount = 12
    RANDOM.shuffle(deck)
    return state | dict(hands=[deck[:amount], deck[amount:2*amount]], deck=deck[2*amount:])


def neighbors(cell):
    row, column = divmod(cell, 7)
    for delta in (-1, 1):
        if 0 <= row+delta < 7:
            yield cell+7*delta
        if 0 <= column+delta < 7:
            yield cell+delta


def edge(cell, target):
    return min(cell, target), max(cell, target)


def has_route(start_cell, goal, walls):
    queue = deque([start_cell])
    seen = {start_cell}
    while queue:
        cell = queue.popleft()
        if cell // 7 == goal:
            return True
        for target in neighbors(cell):
            if target not in seen and edge(cell, target) not in walls:
                seen.add(target)
                queue.append(target)
    return False


def race_steps(pawns, side, walls):
    cell, opponent = pawns[side], pawns[1-side]
    candidates = []
    for target in neighbors(cell):
        if edge(cell, target) in walls:
            continue
        if target != opponent:
            candidates.append(target)
        else:
            beyond = 2*opponent-cell
            if beyond in neighbors(opponent) and edge(opponent, beyond) not in walls:
                candidates.append(beyond)
            else:
                candidates.extend(other for other in neighbors(opponent)
                                  if other != cell and edge(opponent, other) not in walls)
    return candidates


def race(state, side, data):
    begin, target = data.get('from'), data.get('to')
    if type(target) is not int or not 0 <= target < 49:
        return False
    walls = {tuple(wall) for wall in state['walls']}
    if data.get('play') == 'step':
        if target not in race_steps(state['pawns'], side, walls):
            return False
        state['pawns'][side] = target
        if target // 7 == (6, 0)[side]:
            state['result'] = dict(winner=side, reason='goal')
        return True
    if (data.get('play') != 'wall' or type(begin) is not int or not 0 <= begin < 49
            or target not in neighbors(begin) or not state['barriers'][side]):
        return False
    barrier = edge(begin, target)
    if barrier in walls:
        return False
    walls.add(barrier)
    if not all(has_route(cell, goal, walls) for cell, goal in zip(state['pawns'], (6, 0))):
        return False
    state['walls'].append(list(barrier))
    state['barriers'][side] -= 1
    return True


def draw(state, side):
    if not state['deck'] and len(state.get('discard', ())) > 1:
        state['deck'] = state['discard'][:-1]
        state['discard'] = state['discard'][-1:]
        RANDOM.shuffle(state['deck'])
    if state['deck']:
        state['hands'][side].append(state['deck'].pop())


def match_card(state, card):
    return card[0] is None or card[0] == state['color'] or card[1] == state['discard'][-1][1]


def color_rush(state, side, data):
    hand = state['hands'][side]
    if data.get('play') == 'draw':
        draw(state, side)
        return True
    index = data.get('card')
    if data.get('play') != 'card' or type(index) is not int or not 0 <= index < len(hand):
        return False
    card = hand[index]
    color = card[0] or data.get('color')
    if color not in COLORS or not match_card(state, card):
        return False
    state['discard'].append(hand.pop(index))
    state['color'] = color
    if card[1] == '+2':
        draw(state, 1-side)
        draw(state, 1-side)
    return True


def ordered_group(tiles):
    if len(tiles) < 3:
        return None
    ranks = sorted(tile[1] for tile in tiles)
    colors = {tile[0] for tile in tiles}
    if ranks[0] == ranks[-1] and len(colors) == len(tiles):
        return sorted(tiles)
    if len(colors) == 1 and ranks == list(range(ranks[0], ranks[-1]+1)):
        return sorted(tiles, key=lambda tile: tile[1])
    return None


def number_meld(state, side, data):
    hand = state['hands'][side]
    if data.get('play') == 'draw':
        state['passes'] = 0 if state['deck'] else state['passes']+1
        draw(state, side)
        if state['passes'] == 2:
            first, second = [sum(tile[1] for tile in cards) for cards in state['hands']]
            state['result'] = dict(winner=None if first == second else int(second < first), reason='tiles')
        return True
    indexes, target = data.get('cards'), data.get('group')
    if (data.get('play') != 'meld' or not isinstance(indexes, list) or not 1 <= len(indexes) <= 12
            or any(type(index) is not int or not 0 <= index < len(hand) for index in indexes)
            or len(set(indexes)) != len(indexes)):
        return False
    tiles = [hand[index] for index in indexes]
    groups = state['groups']
    if target is not None:
        if type(target) is not int or not 0 <= target < len(groups) or not state['opened'][side]:
            return False
        tiles = groups[target] + tiles
    combination = ordered_group(tiles)
    if combination is None or (not state['opened'][side] and sum(tile[1] for tile in tiles) < 24):
        return False
    if target is None:
        groups.append(combination)
    else:
        groups[target] = combination
    for index in sorted(indexes, reverse=True):
        hand.pop(index)
    state['opened'][side] = True
    state['passes'] = 0
    return True


def apply(state, side, data):
    rule = {'route-race': race, 'color-rush': color_rush, 'number-meld': number_meld}[state['variant']]
    if side != state['turn'] or not rule(state, side, data):
        return False
    if 'hands' in state and not state['hands'][side]:
        state['result'] = dict(winner=side, reason='empty')
    state['turn'] = 1-side
    return True


def for_viewer(state, side):
    public = dict(turn=state['turn'], result=state['result'], colors=['jade-side', 'coral-side'],
                  variant=state['variant'], scoring=False)
    if state['variant'] == 'route-race':
        return (public | {key: state[key] for key in ('pawns', 'walls', 'barriers')}
                | dict(steps=race_steps(state['pawns'], state['turn'], {tuple(wall) for wall in state['walls']})))
    public.update(counts=[len(hand) for hand in state['hands']], remaining=len(state['deck']),
                  hand=[] if side is None else state['hands'][side])
    if state['variant'] == 'color-rush':
        public.update(top=state['discard'][-1], color=state['color'],
                      playable=[] if side is None else [
                          index for index, card in enumerate(public['hand']) if match_card(state, card)])
    else:
        public.update(groups=state['groups'], opened=state['opened'])
    return public
