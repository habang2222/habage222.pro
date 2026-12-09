"""Rules for the site's card, route and number games."""
from collections import deque
from secrets import SystemRandom


ROUTE_SIZE = 9
LEGACY_ROUTE_SIZE = 7
VARIANTS = {'color-rush': 0, 'route-race': ROUTE_SIZE, 'number-meld': 0}
COLORS = ('coral', 'gold', 'jade', 'indigo')
PLAYER_COLORS = ('jade-side', 'coral-side', 'gold-side', 'indigo-side')
RANDOM = SystemRandom()


def start(mode, capacity=2, size=None):
    state = dict(turn=0, result=None, variant=mode, out=[])
    if mode == 'route-race':
        size = size or ROUTE_SIZE
        middle = size//2
        pawns = [middle,size*(size-1)+middle,middle*size,middle*size+size-1]
        return state | dict(pawns=pawns[:capacity], boardSize=size, walls=[], fences=[],
                            barriers=[6 if capacity == 2 else 4]*capacity)
    if mode == 'color-rush':
        deck = [[color, str(rank)] for color in COLORS for rank in range(8) for _ in range(2)]
        deck += [[color, '+2'] for color in COLORS] + [[None, '*'] for _ in range(4)]
        card = deck.pop(RANDOM.randrange(64))
        state.update(discard=[card], color=card[0])
        amount = 7
    else:
        deck = [[color, rank] for color in COLORS for rank in range(1, 13) for _ in range(2)]
        deck += [[None,'*'],[None,'*']]
        state.update(groups=[], opened=[False]*capacity, passes=0)
        amount = 12
    RANDOM.shuffle(deck)
    return state | dict(hands=[deck[seat*amount:(seat+1)*amount] for seat in range(capacity)],
                        deck=deck[capacity*amount:])


def neighbors(cell, size):
    row, column = divmod(cell,size)
    for delta in (-1, 1):
        if 0 <= row+delta < size:
            yield cell+size*delta
        if 0 <= column+delta < size:
            yield cell+delta


def edge(cell, target):
    return min(cell, target), max(cell, target)


def route_goals(size):
    return (range(size*(size-1),size*size),range(size),
            range(size-1,size*size,size),range(0,size*size,size))


def has_route(start_cell, goal, walls, size):
    queue = deque([start_cell])
    seen = {start_cell}
    while queue:
        cell = queue.popleft()
        if cell in goal:
            return True
        for target in neighbors(cell,size):
            if target not in seen and edge(cell, target) not in walls:
                seen.add(target)
                queue.append(target)
    return False


def race_steps(pawns, side, walls, out, size):
    cell = pawns[side]
    occupied = {pawn for index, pawn in enumerate(pawns) if index not in out}
    candidates = set()
    for target in neighbors(cell,size):
        if edge(cell, target) in walls:
            continue
        if target not in occupied:
            candidates.add(target)
        else:
            beyond = 2*target-cell
            if beyond in neighbors(target,size) and beyond not in occupied and edge(target,beyond) not in walls:
                candidates.add(beyond)
            else:
                candidates.update(other for other in neighbors(target,size)
                                  if other not in occupied and edge(target,other) not in walls)
    return sorted(candidates)


def valid_cell(cell, size):
    return type(cell) is int and 0 <= cell < size*size


def race_wall(state, side, data, walls, size, goals):
    if not state['barriers'][side]:
        return False
    if size == LEGACY_ROUTE_SIZE:
        begin,target = data.get('from'),data.get('to')
        if not valid_cell(begin,size) or not valid_cell(target,size) or target not in neighbors(begin,size):
            return False
        segments = (edge(begin,target),)
    else:
        row,column,direction = data.get('row'),data.get('column'),data.get('direction')
        if (type(row) is not int or type(column) is not int or not 0 <= row < size-1
                or not 0 <= column < size-1 or direction not in ('horizontal','vertical')):
            return False
        if any(fence[:2] == [row,column] for fence in state['fences']):
            return False
        anchor = row*size+column
        stride, adjoining = (size,1) if direction == 'horizontal' else (1,size)
        segments = ((anchor,anchor+stride),(anchor+adjoining,anchor+adjoining+stride))
    if any(segment in walls for segment in segments):
        return False
    walls.update(segments)
    if not all(has_route(state['pawns'][index],goals[index],walls,size) for index in active_sides(state)):
        return False
    state['walls'].extend(map(list,segments))
    if size != LEGACY_ROUTE_SIZE:
        state['fences'].append([row,column,direction])
    state['barriers'][side] -= 1
    return True


def race(state, side, data):
    size = state.get('boardSize',LEGACY_ROUTE_SIZE)
    goals = route_goals(size)
    walls = {tuple(wall) for wall in state['walls']}
    if data.get('play') == 'wall':
        return race_wall(state,side,data,walls,size,goals)
    target = data.get('to')
    if data.get('play') != 'step' or not valid_cell(target,size):
        return False
    if target not in race_steps(state['pawns'],side,walls,state.get('out',[]),size):
        return False
    state['pawns'][side] = target
    if target in goals[side]:
        state['result'] = dict(winner=side,reason='goal')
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
        receiver = next_side(state, side)
        draw(state, receiver)
        draw(state, receiver)
    return True


def ordered_group(tiles):
    if len(tiles) < 3:
        return None
    numbered = [tile for tile in tiles if tile[0] is not None]
    stars = len(tiles)-len(numbered)
    if stars > 1:
        return None
    ranks = sorted(tile[1] for tile in numbered)
    colors = {tile[0] for tile in numbered}
    if not stars and ranks[0] == ranks[-1] and len(colors) == len(tiles):
        return sorted(tiles)
    if len(colors) == 1 and ranks == list(range(ranks[0], ranks[-1]+1)):
        ordered = sorted(numbered,key=lambda tile:tile[1])
        if not stars:
            return ordered
        if ranks[-1] < 12:
            return ordered+[[None,'*']]
        if ranks[0] > 1:
            return [[None,'*']]+ordered
    return None


def tile_points(tiles, star=0):
    return sum(value if color else star for color,value in tiles)


def commit_groups(state, side, groups, used_cards):
    for index in sorted(used_cards,reverse=True):
        state['hands'][side].pop(index)
    state['groups'] = groups
    state['opened'][side] = True
    state['passes'] = 0


def rearrange_numbers(state, side, layout):
    groups = state['groups']
    hand = state['hands'][side]
    opened = state['opened'][side]
    if not isinstance(layout,list) or not 1 <= len(layout) <= 32:
        return False
    used_cards, used_table = set(), set()
    formed = []
    for refs in layout:
        if not isinstance(refs,list) or not 3 <= len(refs) <= 12:
            return False
        tiles = []
        for ref in refs:
            if not isinstance(ref,dict):
                return False
            index = ref.get('index')
            if type(index) is not int or index < 0:
                return False
            if ref.get('source') == 'hand':
                if index >= len(hand) or index in used_cards:
                    return False
                used_cards.add(index)
                tiles.append(hand[index])
            elif ref.get('source') == 'table' and opened:
                group = ref.get('group')
                if type(group) is not int or not 0 <= group < len(groups) or index >= len(groups[group]):
                    return False
                key = group,index
                if key in used_table:
                    return False
                used_table.add(key)
                tiles.append(groups[group][index])
            else:
                return False
        group = ordered_group(tiles)
        if group is None:
            return False
        formed.append(group)
    if not used_cards:
        return False
    if opened:
        if len(used_table) != sum(map(len,groups)):
            return False
    else:
        if sum(tile_points(group) for group in formed) < 24:
            return False
        formed = groups+formed
    commit_groups(state,side,formed,used_cards)
    return True


def number_meld(state, side, data):
    hand = state['hands'][side]
    if data.get('play') == 'draw':
        state['passes'] = 0 if state['deck'] else state['passes']+1
        draw(state, side)
        playing = active_sides(state)
        if state['passes'] >= len(playing):
            scores = {player:tile_points(state['hands'][player],star=12) for player in playing}
            best = [player for player, score in scores.items() if score == min(scores.values())]
            state['result'] = dict(winner=best[0] if len(best) == 1 else None, reason='tiles')
        return True
    if data.get('play') == 'layout':
        return rearrange_numbers(state,side,data.get('layout'))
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
    if combination is None or (not state['opened'][side] and tile_points(tiles) < 24):
        return False
    if target is None:
        groups.append(combination)
    else:
        groups[target] = combination
    commit_groups(state,side,groups,indexes)
    return True


def active_sides(state):
    count = len(state['pawns'] if 'pawns' in state else state['hands'])
    return [player for player in range(count) if player not in state.get('out',[])]


def next_side(state, side):
    playing = active_sides(state)
    return next((player for player in playing if player > side),playing[0])


def resign(state, side):
    out = state.setdefault('out',[])
    if side in out:
        return False
    out.append(side)
    remaining = active_sides(state)
    if len(remaining) == 1:
        state['result'] = dict(winner=remaining[0],reason='resign')
    elif state['turn'] == side:
        state['turn'] = next_side(state, side)
    return True


def apply(state, side, data):
    rule = {'route-race': race, 'color-rush': color_rush, 'number-meld': number_meld}[state['variant']]
    if side != state['turn'] or not rule(state, side, data):
        return False
    if 'hands' in state and not state['hands'][side]:
        state['result'] = dict(winner=side, reason='empty')
    state['turn'] = next_side(state, side)
    return True


def for_viewer(state, side):
    out = state.get('out',[])
    colors = PLAYER_COLORS[:len(state.get('pawns',state.get('hands')))]
    public = dict(turn=state['turn'], result=state['result'], colors=colors, out=out,
                  variant=state['variant'], scoring=False)
    if state['variant'] == 'route-race':
        size = state.get('boardSize',LEGACY_ROUTE_SIZE)
        walls = {tuple(wall) for wall in state['walls']}
        return (public | {key: state[key] for key in ('pawns', 'walls', 'barriers')}
                | dict(boardSize=size,fences=state.get('fences',[]),
                       steps=race_steps(state['pawns'],state['turn'],walls,out,size)))
    public.update(counts=[len(hand) for hand in state['hands']], remaining=len(state['deck']),
                  hand=[] if side is None else state['hands'][side])
    if state['variant'] == 'color-rush':
        public.update(top=state['discard'][-1], color=state['color'],
                      playable=[] if side is None else [
                          index for index, card in enumerate(public['hand']) if match_card(state, card)])
    else:
        public.update(groups=state['groups'], opened=state['opened'])
    return public
