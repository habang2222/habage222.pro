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
  let state, side, active, match, lastFrame, renderKey;
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  function reset() {
    tiles.clear();
    group = wild = null;
    wallMode = false;
  }
  function clear() {
    reset();
    lastFrame = renderKey = null;
  }
  function handArea(arena, items) {
    if (side === null) return;
    const label = state.variant === 'color-rush' ? `내 손패 · ${items.length}장` : `내 손패 · ${items.length}개`;
    arena.append(element('p','variant-hand-label',label));
    const hand = element('div','variant-hand');
    hand.dataset.hand = side;
    hand.append(...items);
    arena.append(hand);
  }
  function drawButton(actionText, countText) {
    const deck = button('',() => play({play:'draw'}),!active,'variant-deck');
    deck.append(element('strong','',actionText),element('small','',countText));
    return deck;
  }
  function opponents(arena) {
    const other = match.names.map((name,player) => ({name,player})).filter(({name,player}) => name && player !== side);
    if (!other.length) return;
    const racks = element('div','opponent-racks');
    const isColor = state.variant === 'color-rush';
    for (const {name,player} of other) {
      const count = state.counts[player];
      const onTurn = match.ready && !state.result && player === state.turn;
      const rack = element('section','opponent-rack'+(onTurn ? ' active-rack' : ''));
      rack.dataset.hand = player;
      const status = state.out?.includes(player) ? '기권' : onTurn ? '내는 중' : '';
      const heading = element('div','rack-heading');
      heading.append(element('strong','',name));
      if (status) heading.append(element('span','rack-status',status));
      const spread = element('div','card-rack'+(isColor ? '' : ' tile-rack'));
      spread.setAttribute('aria-hidden','true');
      const shown = Math.min(count,12);
      for (let index = 0; index < shown; index++) {
        spread.append(element('span','card-back'));
      }
      if (!shown) spread.append(element('span','empty-rack','—'));
      rack.append(heading,spread,element('span','rack-count',isColor ? `${count}장` : `${count}개`));
      racks.append(rack);
    }
    arena.append(racks);
  }
  function renderColor(arena) {
    opponents(arena);
    const table = element('div','variant-table');
    const ruling = element('div','open-card');
    ruling.append(token(state.top,null,false,state.color),element('span','table-caption','공개 카드'));
    table.append(drawButton('한 장 뽑기',`${state.remaining}장`),ruling);
    arena.append(table);
    handArea(arena,state.hand.map((card,index) => token(card,() => {
      if (card[0]) play({play:'card',card:index});
      else { wild = index; draw(); }
    },!active || !state.playable.includes(index))));
    if (wild !== null && active) {
      const tools = element('div','game-actions wild-tools');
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
    opponents(arena);
    const center = element('div','meld-center');
    const table = element('div','variant-table meld-table');
    if (!state.groups.length) table.append(element('p','game-hint','아직 내려놓은 조합이 없습니다.'));
    for (const [index, cards] of state.groups.entries()) {
      const node = button('',() => {
        group = group === index ? null : index;
        draw();
      },!active || !state.opened[side],'meld-group');
      node.setAttribute('aria-label',index+1+'번 조합');
      node.dataset.choice = 'group-'+index;
      node.setAttribute('aria-pressed',String(group === index));
      node.append(...cards.map(card => token(card)));
      table.append(node);
    }
    center.append(drawButton(state.remaining ? '타일 뽑기' : '한 차례 쉬기',`${state.remaining}개`),table);
    arena.append(center);
    handArea(arena,state.hand.map((card,index) => {
      const node = token(card,() => {
        if (tiles.has(index)) tiles.delete(index);
        else tiles.add(index);
        draw();
      },!active);
      node.dataset.choice = 'tile-'+index;
      node.setAttribute('aria-pressed',String(tiles.has(index)));
      return node;
    }));
    if (side === null) return;
    const tools = element('div','game-actions');
    const submit = button(group === null ? '새 조합 내기' : '선택한 조합에 붙이기',
      () => play({play:'meld',cards:[...tiles],group}),!active || tiles.size < (group === null ? 3 : 1),'game-button primary');
    tools.append(submit,element('span','game-hint',`선택 ${tiles.size}개`));
    arena.append(tools);
  }
  function renderRace(arena) {
    const barrierCounts = state.barriers.map((count,index) => `${racers[index]} ${count}개`).join(' · ');
    const toolbar = element('div','race-toolbar');
    toolbar.append(element('p','game-hint','남은 장벽 · '+barrierCounts));
    if (side !== null) {
      const tools = element('div','game-actions');
      tools.append(button('말 이동',() => { wallMode = false; draw(); },!active,
        wallMode ? 'game-button' : 'game-button primary'));
      tools.append(button('장벽 놓기',() => { wallMode = true; draw(); },!active || !state.barriers[side],
        wallMode ? 'game-button primary' : 'game-button'));
      toolbar.append(tools);
    }
    arena.append(toolbar);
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
        square.dataset.cell = cell;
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
    const focused = document.activeElement?.dataset.choice;
    const arena = element('div','variant-arena '+(state.variant === 'route-race' ? 'race-arena' : 'card-arena '+state.variant));
    const view = {'color-rush':renderColor,'number-meld':renderNumbers,'route-race':renderRace}[state.variant];
    view(arena);
    root.replaceChildren(arena);
    if (focused) root.querySelector(`[data-choice="${focused}"]`)?.focus({preventScroll:true});
  }
  function animateFrom(piece, source, delay = 0, rotation = -12) {
    if (!piece || !source || typeof piece.animate !== 'function') return;
    const from = source.getBoundingClientRect(), to = piece.getBoundingClientRect();
    if (!from.width || !to.width) return;
    const x = from.left+from.width/2-to.left-to.width/2;
    const y = from.top+from.height/2-to.top-to.height/2;
    piece.animate([
      {transform:`translate(${x}px,${y}px) rotate(${rotation}deg) scale(.64)`, opacity:.3},
      {transform:'translate(0,0) rotate(0) scale(1)'}
    ],{duration:290,delay,easing:'cubic-bezier(.2,.72,.26,1)',fill:'backwards'});
  }
  function playMotion(previous) {
    if (!match.ready || reducedMotion.matches) return;
    const before = previous?.round === match.round && previous.ready ? previous.position : null;
    if (state.variant === 'route-race') {
      if (!before) return;
      for (const [player,cell] of state.pawns.entries()) {
        const oldCell = before.pawns[player];
        if (cell !== oldCell) {
          animateFrom(root.querySelector(`[data-cell="${cell}"] .route-pawn`),
            root.querySelector(`[data-cell="${oldCell}"]`),0,0);
        }
      }
      return;
    }
    const deck = root.querySelector('.variant-deck');
    for (const [player,count] of state.counts.entries()) {
      const hand = root.querySelector(`[data-hand="${player}"]`);
      if (!hand) continue;
      const difference = count-(before?.counts[player] ?? 0);
      if (difference > 0) {
        const arriving = [...hand.querySelectorAll('.game-token,.card-back')].slice(-Math.min(difference,7));
        arriving.forEach((piece,index) => animateFrom(piece,deck,index*28));
      }
      if (difference < 0 && before) {
        if (state.variant === 'color-rush') animateFrom(root.querySelector('.open-card .game-token'),hand);
        else {
          const changed = state.groups.findIndex((tiles,index) => JSON.stringify(tiles) !== JSON.stringify(before.groups[index]));
          if (changed !== -1) animateFrom(root.querySelector(`[data-choice="group-${changed}"]`),hand);
        }
      }
    }
  }
  return {
    reset, clear,
    render(position, context) {
      const key = `${context.round}/${context.version}/${context.player}/${context.active}`;
      if (key === renderKey) return;
      const previous = lastFrame;
      state = position;
      match = context;
      side = context.player;
      active = context.active;
      renderKey = key;
      lastFrame = {round:context.round,ready:context.ready,position};
      draw();
      playMotion(previous);
    }
  };
}
