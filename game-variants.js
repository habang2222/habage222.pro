const colors = {coral:'산호', gold:'금색', jade:'비취', indigo:'남색'};
const racers = ['비취','산호','금색','남색'];

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(label, click, disabled = false, className = 'game-button') {
  const node = element('button',className,label);
  node.type = 'button';
  node.disabled = disabled;
  node.addEventListener('click',click);
  return node;
}

function token(card, click = null, disabled = false, chosenColor = null) {
  const [color,rank] = card;
  const pigment = color || chosenColor;
  const name = pigment ? colors[pigment] : '색 변경';
  const label = rank === '*' ? '✦' : String(rank);
  const node = click ? button('',click,disabled,'game-token') : element('span','game-token');
  node.classList.add(pigment || 'wild');
  node.setAttribute('aria-label',name+' '+label);
  node.append(element('span','',label));
  return node;
}

function barrierKey(first, second) {
  return Math.min(first,second)+','+Math.max(first,second);
}

export function createVariantView(root, play) {
  let tiles = new Set(), group = null, wild = null, wallMode = false;
  let state, side, active;
  function reset() {
    tiles.clear();
    group = wild = null;
    wallMode = false;
  }
  function handArea(arena, items) {
    if (side === null) return;
    arena.append(element('p','variant-hand-label','내 손패'));
    const hand = element('div','variant-hand');
    hand.append(...items);
    arena.append(hand);
  }
  function drawButton(text = '한 장 뽑기') {
    return button(text,() => play({play:'draw'}),!active,'variant-deck');
  }
  function renderColor(arena) {
    const table = element('div','variant-table');
    const ruling = element('div','');
    ruling.append(token(state.top,null,false,state.color));
    table.append(drawButton(),ruling);
    arena.append(table);
    handArea(arena,state.hand.map((card,index) => token(card,() => {
      if (card[0]) play({play:'card',card:index});
      else { wild = index; draw(); }
    },!active || !state.playable.includes(index))));
    if (wild !== null && active) {
      const tools = element('div','game-actions');
      tools.setAttribute('aria-label','새 카드 색 선택');
      for (const [color,label] of Object.entries(colors)) {
        const swatch = button('',() => play({play:'card',card:wild,color}),false,'game-token color-swatch '+color);
        swatch.setAttribute('aria-label',label);
        tools.append(swatch);
      }
      tools.append(button('취소',() => { wild = null; draw(); }));
      arena.append(tools);
    }
  }
  function renderNumbers(arena) {
    const table = element('div','variant-table meld-table');
    if (!state.groups.length) table.append(element('p','game-hint','아직 내려놓은 조합이 없습니다.'));
    for (const [index, cards] of state.groups.entries()) {
      const node = button('',() => {
        group = group === index ? null : index;
        draw();
      },!active || !state.opened[side],'meld-group');
      node.setAttribute('aria-label',index+1+'번 조합');
      node.setAttribute('aria-pressed',String(group === index));
      node.append(...cards.map(card => token(card)));
      table.append(node);
    }
    arena.append(table);
    handArea(arena,state.hand.map((card,index) => {
      const node = token(card,() => {
        if (tiles.has(index)) tiles.delete(index);
        else tiles.add(index);
        draw();
      },!active);
      node.setAttribute('aria-pressed',String(tiles.has(index)));
      return node;
    }));
    if (side === null) return;
    const tools = element('div','game-actions');
    const submit = button(group === null ? '새 조합 내기' : '선택한 조합에 붙이기',
      () => play({play:'meld',cards:[...tiles],group}),!active || tiles.size < (group === null ? 3 : 1),'game-button primary');
    tools.append(submit,button(state.remaining ? '타일 뽑기' : '한 차례 쉬기',() => play({play:'draw'}),!active));
    arena.append(tools,element('p','game-hint',`선택 ${tiles.size}개 · 남은 더미 ${state.remaining}개`));
  }
  function renderRace(arena) {
    const barrierCounts = state.barriers.map((count,index) => `${racers[index]} ${count}개`).join(' · ');
    const status = element('p','game-hint','남은 장벽 · '+barrierCounts);
    arena.append(status);
    if (side !== null) {
      const tools = element('div','game-actions');
      tools.append(button('말 이동',() => { wallMode = false; draw(); },!active,
        wallMode ? 'game-button' : 'game-button primary'));
      tools.append(button('장벽 놓기',() => { wallMode = true; draw(); },!active || !state.barriers[side],
        wallMode ? 'game-button primary' : 'game-button'));
      arena.append(tools);
    }
    const grid = element('div','route-grid');
    grid.setAttribute('aria-label','쿼리도 7×7 게임판');
    const walls = new Set(state.walls.map(pair => pair.join(',')));
    function wall(cell, target, description) {
      const blocked = walls.has(barrierKey(cell,target));
      const node = button('',() => play({play:'wall',from:cell,to:target}),
        blocked || !active || !wallMode,'route-edge'+(blocked ? ' blocked' : ''));
      node.setAttribute('aria-label',description+(blocked ? ' · 장벽 있음' : ' · 장벽 놓기'));
      return node;
    }
    for (let row = 0; row < 7; row++) {
      for (let column = 0; column < 7; column++) {
        const cell = row*7+column;
        const owner = state.pawns.findIndex((pawn,player) => pawn === cell && !state.out.includes(player));
        const goals = ['route-square'];
        if (row === 0) goals.push('goal-top');
        if (row === 6) goals.push('goal-bottom');
        if (column === 6 && state.pawns.length >= 3) goals.push('goal-right');
        if (column === 0 && state.pawns.length >= 4) goals.push('goal-left');
        const square = button('',() => play({play:'step',to:cell}),!active || wallMode || !state.steps.includes(cell),
          goals.join(' '));
        square.setAttribute('aria-label',`${column+1}열 ${row+1}행`+(owner === -1 ? '' : ` ${racers[owner]} 말`));
        if (owner !== -1) square.append(element('span','route-pawn '+state.colors[owner],racers[owner][0]));
        grid.append(square);
        if (column < 6) grid.append(wall(cell,cell+1,`${row+1}행의 ${column+1}·${column+2}열 사이`));
      }
      if (row === 6) continue;
      for (let column = 0; column < 7; column++) {
        const cell = row*7+column;
        grid.append(wall(cell,cell+7,`${column+1}열의 ${row+1}·${row+2}행 사이`));
        if (column < 6) grid.append(element('span',''));
      }
    }
    arena.append(grid);
  }
  function draw() {
    const arena = element('div','variant-arena');
    const view = {'color-rush':renderColor,'number-meld':renderNumbers,'route-race':renderRace}[state.variant];
    view(arena);
    root.replaceChildren(arena);
  }
  return {
    reset,
    render(position, player, canMove) {
      state = position;
      side = player;
      active = canMove;
      draw();
    }
  };
}
