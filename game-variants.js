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
  const tiles = new Set();
  let wild = null, wallMode = false;
  let wallDirection = 'horizontal';
  let tray = [], arrange = false, selectedSlot = null, draggedTile = null;
  let draft = null, selectedTile = null;
  let state, side, active, match, lastFrame, renderKey;
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  function reset() {
    tiles.clear();
    wild = null;
    wallMode = false;
  }
  function clear() {
    reset();
    wallDirection = 'horizontal';
    tray = [];
    arrange = false;
    selectedSlot = draggedTile = null;
    clearDraft();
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
  function reconcileTray(previous, player) {
    const keepLayout = previous?.round === match.round && previous.player === player;
    if (!keepLayout) {
      tray = [];
      arrange = false;
      selectedSlot = draggedTile = null;
    }
    const key = card => card.join(':');
    const available = new Map();
    for (const [index, card] of state.hand.entries()) {
      const id = key(card);
      if (!available.has(id)) available.set(id,[]);
      available.get(id).push(index);
    }
    tray = tray.map(index => index === null ? null : available.get(key(previous.position.hand[index]))?.shift() ?? null);
    const remaining = [...available.values()].flat().sort((a,b) => a-b);
    const missing = Math.max(0,24-tray.length,state.hand.length+6-tray.length);
    tray.push(...Array(missing).fill(null));
    for (const index of remaining) tray[tray.indexOf(null)] = index;
    if (selectedSlot !== null && tray[selectedSlot] === null) selectedSlot = null;
  }
  function moveTile(from, to) {
    if (tray[from] == null) return;
    [tray[from],tray[to]] = [tray[to],tray[from]];
    selectedSlot = draggedTile = null;
    draw(`rack-${to}`);
  }
  function sortTray(byColor) {
    const pigments = Object.keys(colors);
    const order = index => {
      const [color,number] = state.hand[index];
      return color === null ? 100 : byColor ? pigments.indexOf(color)*20+number : number*4+pigments.indexOf(color);
    };
    const occupied = tray.filter(index => index !== null).sort((a,b) => order(a)-order(b));
    tray = [...occupied,...Array(tray.length-occupied.length).fill(null)];
    selectedSlot = null;
    draw();
  }
  function clearDraft() {
    draft = selectedTile = null;
  }
  function tileKey(ref) {
    return ref.source === 'hand' ? 'hand-'+ref.index : 'table-'+ref.group+'-'+ref.index;
  }
  function prepareDraft() {
    const existing = state.opened[side] ? state.groups.map((cards,group) =>
      cards.map((_,index) => ({source:'table',group,index}))) : [];
    draft = {groups:existing.length ? existing : [[]],temporary:[]};
    selectedTile = null;
    arrange = false;
    selectedSlot = null;
    tiles.clear();
  }
  function beginDraft() {
    prepareDraft();
    draw();
  }
  function chooseDraftTile(ref) {
    selectedTile = selectedTile && tileKey(selectedTile) === tileKey(ref) ? null : ref;
    draw();
  }
  function placeDraftTile(ref, target) {
    for (const zone of [...draft.groups,draft.temporary]) {
      const index = zone.findIndex(tile => tileKey(tile) === tileKey(ref));
      if (index >= 0) { zone.splice(index,1); break; }
    }
    if (target) target.push(ref);
  }
  function moveDraftTile(target, ref = selectedTile) {
    if (!ref) return;
    placeDraftTile(ref,target);
    selectedTile = null;
    draw();
  }
  function stageOnTable(refs, group = null) {
    if (!active || arrange) return;
    prepareDraft();
    if (group === null && draft.groups.at(-1).length) draft.groups.push([]);
    const target = group === null ? draft.groups.at(-1) : draft.groups[group];
    for (const ref of refs) placeDraftTile(ref,target);
    draw('meld-editor-title');
  }
  function handRefs() {
    return [...tiles].map(index => ({source:'hand',index}));
  }
  function allowDrag(node, ref) {
    node.draggable = true;
    node.addEventListener('dragstart',event => {
      draggedTile = ref;
      event.dataTransfer.setData('text/plain',tileKey(ref));
      event.dataTransfer.effectAllowed = 'move';
    });
    node.addEventListener('dragend',() => {
      draggedTile = null;
      root.querySelectorAll('.tile-drop-target').forEach(zone => zone.classList.remove('tile-drop-target'));
    });
  }
  function allowDrop(node, receive, canDrop = () => true) {
    node.addEventListener('dragover',event => {
      if (!draggedTile || !canDrop(draggedTile)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      node.classList.add('tile-drop-target');
    });
    node.addEventListener('dragleave',event => {
      if (!(event.relatedTarget instanceof window.Node) || !node.contains(event.relatedTarget)) {
        node.classList.remove('tile-drop-target');
      }
    });
    node.addEventListener('drop',event => {
      if (!draggedTile || !canDrop(draggedTile)) return;
      event.preventDefault();
      event.stopPropagation();
      const ref = draggedTile;
      draggedTile = null;
      node.classList.remove('tile-drop-target');
      receive(ref);
    });
  }
  function draftZone(label, contents, className, key) {
    const zone = element('section','meld-zone'+className);
    allowDrop(zone,ref => moveDraftTile(contents,ref));
    const heading = element('div','meld-zone-heading');
    const put = button('여기에 놓기',() => moveDraftTile(contents),!selectedTile);
    put.dataset.choice = 'place-'+key;
    heading.append(element('strong','',label),put);
    const cards = element('div','meld-zone-tiles');
    for (const ref of contents) {
      const card = ref.source === 'hand' ? state.hand[ref.index] : state.groups[ref.group][ref.index];
      const node = token(card,() => chooseDraftTile(ref));
      allowDrag(node,ref);
      node.dataset.choice = tileKey(ref);
      node.setAttribute('aria-pressed',String(selectedTile !== null && tileKey(selectedTile) === tileKey(ref)));
      cards.append(node);
    }
    if (!contents.length) cards.append(element('span','game-hint','빈 공간'));
    zone.append(heading,cards);
    return zone;
  }
  function renderEditor(arena) {
    const panel = element('section','meld-editor');
    const opened = state.opened[side];
    const title = element('h3','',opened ? '테이블 편집' : '첫 등록');
    title.tabIndex = -1;
    title.dataset.choice = 'meld-editor-title';
    panel.append(title);
    panel.append(element('p','game-hint',opened
      ? '타일을 끌어 놓거나 선택 후 ‘여기에 놓기’를 누르세요. 모든 타일을 조합에 넣은 뒤 확정하세요.'
      : '손패로 하나 이상의 새 조합을 만드세요. 첫 등록은 숫자 합계 24점 이상입니다.'));
    const zones = element('div','meld-zones');
    for (const [index, contents] of draft.groups.entries()) {
      const zone = draftZone(`조합 ${index+1}`,contents,'',index);
      zones.append(zone);
    }
    panel.append(zones,draftZone('임시 공간',draft.temporary,' meld-temporary','temporary'));
    const controls = element('div','game-actions meld-editor-tools');
    const layout = draft.groups.filter(tiles => tiles.length);
    const hasHandTile = layout.some(group => group.some(ref => ref.source === 'hand'));
    const invalid = !hasHandTile || draft.temporary.length || layout.some(group => group.length < 3);
    controls.append(
      button('새 조합',() => { draft.groups.push([]); draw(); },draft.groups.length >= 32),
      button('손패로 돌리기',() => moveDraftTile(null),selectedTile?.source !== 'hand'),
      button('되돌리기',beginDraft),
      button('취소',() => { clearDraft(); draw(); }),
      button('조합 확정',() => play({play:'layout',layout}),Boolean(invalid),'game-button primary')
    );
    panel.append(controls);
    arena.append(panel);
  }
  function renderTray(arena) {
    const label = `내 타일 · ${state.hand.length}개`;
    const header = element('div','tile-tray-header');
    header.append(element('p','variant-hand-label',label));
    const controls = element('div','tile-tray-controls');
    const toggle = button(arrange ? '배치 완료' : '배치 바꾸기',() => {
      arrange = !arrange;
      selectedSlot = null;
      draw();
    },!state.hand.length,arrange ? 'game-button primary' : 'game-button');
    toggle.dataset.choice = 'rack-edit';
    toggle.setAttribute('aria-pressed',String(arrange));
    controls.append(toggle);
    for (const [sorting,label] of [[false,'숫자순'],[true,'색상순']]) {
      const sorter = button(label,() => sortTray(sorting),state.hand.length < 2);
      sorter.dataset.choice = sorting ? 'rack-sort-color' : 'rack-sort-number';
      controls.append(sorter);
    }
    if (!draft) header.append(controls);
    arena.append(header);
    if (arrange) {
      const tip = selectedSlot === null ? '옮길 타일을 고르거나 끌어 놓으세요.' : '빈칸이나 자리를 바꿀 타일을 선택하세요.';
      arena.append(element('p','game-hint tray-tip',tip));
    }
    const rack = element('div','tile-tray'+(arrange ? ' arranging' : ''));
    rack.dataset.hand = side;
    rack.setAttribute('aria-label','개인 타일 받침대');
    const staged = new Set(draft ? [...draft.groups.flat(),...draft.temporary]
      .filter(ref => ref.source === 'hand').map(ref => ref.index) : []);
    for (const [slot,index] of tray.entries()) {
      const cell = element('div','tile-slot');
      cell.dataset.slot = slot;
      allowDrop(cell,ref => {
        if (draft) placeDraftTile(ref,null);
        selectedTile = null;
        moveTile(tray.indexOf(ref.index),slot);
      },ref => ref.source === 'hand');
      if (staged.has(index)) cell.classList.add('staged-slot');
      else if (index === null) {
        if (arrange) {
          const empty = button('',() => { if (selectedSlot !== null) moveTile(selectedSlot,slot); },
            selectedSlot === null,'tile-empty');
          empty.dataset.choice = 'rack-'+slot;
          empty.setAttribute('aria-label',`받침대 ${slot+1}번 빈칸`);
          cell.append(empty);
        }
      } else {
        const node = token(state.hand[index],() => {
          if (draft) { chooseDraftTile({source:'hand',index}); return; }
          if (arrange) {
            if (selectedSlot !== null && selectedSlot !== slot) { moveTile(selectedSlot,slot); return; }
            selectedSlot = selectedSlot === slot ? null : slot;
          } else if (!active) return;
          else if (tiles.has(index)) tiles.delete(index);
          else tiles.add(index);
          draw();
        });
        node.dataset.choice = 'rack-'+slot;
        node.dataset.tileIndex = index;
        const selected = draft ? selectedTile?.source === 'hand' && selectedTile.index === index
          : arrange ? selectedSlot === slot : tiles.has(index);
        node.setAttribute('aria-pressed',String(selected));
        if (!active && !arrange) node.setAttribute('aria-disabled','true');
        allowDrag(node,{source:'hand',index});
        cell.append(node);
      }
      rack.append(cell);
    }
    arena.append(rack);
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
    const mayPlace = active && !arrange && !draft;
    const mayEdit = mayPlace && state.opened[side];
    if (side !== null && !draft) {
      const newGroup = button('',() => stageOnTable(handRefs()),!mayPlace,'meld-drop-new');
      newGroup.append(element('strong','',tiles.size ? `선택한 타일 ${tiles.size}개 놓기` : '새 조합 놓기'));
      if (mayPlace) {
        newGroup.append(element('small','',tiles.size ? '눌러서 새 조합 만들기' : '타일을 끌어 오거나, 고른 뒤 여기를 누르세요.'));
        allowDrop(newGroup,ref => stageOnTable([ref]));
      }
      table.append(newGroup);
    } else if (!state.groups.length && !draft) {
      table.append(element('p','game-hint','아직 내려놓은 조합이 없습니다.'));
    }
    for (const [index, cards] of state.groups.entries()) {
      const node = button('',() => stageOnTable(handRefs(),index),!mayEdit,'meld-group');
      node.setAttribute('aria-label',`${index+1}번 조합`+(mayEdit ? '에 타일 놓기' : ''));
      node.dataset.choice = 'group-'+index;
      if (mayEdit) allowDrop(node,ref => stageOnTable([ref],index));
      for (const [tileIndex, card] of cards.entries()) {
        const piece = token(card);
        if (mayEdit) allowDrag(piece,{source:'table',group:index,index:tileIndex});
        node.append(piece);
      }
      table.append(node);
    }
    if (!draft || !state.opened[side]) {
      if (!draft) center.append(drawButton(state.remaining ? '타일 뽑기' : '한 차례 쉬기',`${state.remaining}개`));
      else center.classList.add('meld-center-locked');
      center.append(table);
      arena.append(center);
    }
    if (side === null) return;
    if (draft) renderEditor(arena);
    renderTray(arena);
    if (draft) return;
    const tools = element('div','game-actions');
    if (state.opened[side]) {
      tools.append(button('테이블 편집',beginDraft,!mayPlace));
    }
    arena.append(tools);
  }
  function renderRace(arena) {
    const size = state.boardSize ?? 7;
    const wideWall = size === 9;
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
    if (wideWall && wallMode && active) {
      const orientation = element('div','race-orientation');
      orientation.setAttribute('aria-label','두 칸 장벽 방향');
      for (const [direction,label] of [['horizontal','가로'],['vertical','세로']]) {
        const choice = button(label,() => { wallDirection = direction; draw(); },
          false,wallDirection === direction ? 'game-button primary' : 'game-button');
        choice.dataset.choice = 'wall-'+direction;
        choice.setAttribute('aria-pressed',String(wallDirection === direction));
        orientation.append(choice);
      }
      orientation.append(element('span','game-hint','장벽이 시작할 칸 사이를 누르세요.'));
      arena.append(orientation);
    }
    const grid = element('div',`route-grid route-size-${size}`);
    grid.setAttribute('aria-label',`쿼리도 ${size}×${size} 게임판`);
    const walls = new Set(state.walls.map(pair => pair.join(',')));
    const fences = new Set((state.fences ?? []).map(([row,column]) => row+','+column));
    const segments = new Map(), joints = new Map();
    function wall(cell, target, row, column, direction, description) {
      const first = barrierKey(cell,target);
      const blocked = walls.has(first);
      const span = direction === 'horizontal' ? 1 : size;
      const second = barrierKey(cell+span,target+span);
      const joint = row+','+column;
      const fits = !wideWall || (row < size-1 && column < size-1 && direction === wallDirection
        && !fences.has(joint) && !walls.has(second));
      const available = !blocked && active && wallMode && fits;
      const css = 'route-edge '+direction+(blocked ? ' blocked' : '');
      const move = wideWall ? {play:'wall',row,column,direction} : {play:'wall',from:cell,to:target};
      const node = available ? button('',() => play(move),false,css) : element('span',css);
      segments.set(first,node);
      if (available) {
        node.setAttribute('aria-label',description+(wideWall ? '에서 '+(direction === 'horizontal' ? '가로' : '세로')+' 두 칸 장벽 놓기' : ' · 장벽 놓기'));
        if (wideWall) {
          const mark = visible => {
            for (const part of [node,segments.get(second),joints.get(joint)]) part?.classList.toggle('wall-preview',visible);
          };
          node.addEventListener('pointerenter',() => mark(true));
          node.addEventListener('pointerleave',() => mark(node === document.activeElement));
          node.addEventListener('focus',() => mark(true));
          node.addEventListener('blur',() => mark(node.matches(':hover')));
        }
      }
      return node;
    }
    for (let row = 0; row < size; row++) {
      for (let column = 0; column < size; column++) {
        const cell = row*size+column;
        const owner = state.pawns.findIndex((pawn,player) => pawn === cell && !state.out.includes(player));
        const goals = ['route-square'];
        if (row === 0) goals.push('goal-top');
        if (row === size-1) goals.push('goal-bottom');
        if (column === size-1 && state.pawns.length >= 3) goals.push('goal-right');
        if (column === 0 && state.pawns.length >= 4) goals.push('goal-left');
        const square = button('',() => play({play:'step',to:cell}),!active || wallMode || !state.steps.includes(cell),
          goals.join(' '));
        square.dataset.cell = cell;
        square.setAttribute('aria-label',`${column+1}열 ${row+1}행`+(owner === -1 ? '' : ` ${racers[owner]} 말`));
        if (owner !== -1) square.append(element('span','route-pawn '+state.colors[owner],racers[owner][0]));
        grid.append(square);
        if (column < size-1) grid.append(wall(cell,cell+1,row,column,'vertical',`${row+1}행의 ${column+1}·${column+2}열 사이`));
      }
      if (row === size-1) continue;
      for (let column = 0; column < size; column++) {
        const cell = row*size+column;
        grid.append(wall(cell,cell+size,row,column,'horizontal',`${column+1}열의 ${row+1}·${row+2}행 사이`));
        if (column < size-1) {
          const key = row+','+column;
          const joint = element('span','route-joint'+(fences.has(key) ? ' blocked' : ''));
          joints.set(key,joint);
          grid.append(joint);
        }
      }
    }
    arena.append(grid);
  }
  function draw(focus = document.activeElement?.dataset.choice) {
    const arena = element('div','variant-arena '+(state.variant === 'route-race' ? 'race-arena' : 'card-arena '+state.variant));
    const view = {'color-rush':renderColor,'number-meld':renderNumbers,'route-race':renderRace}[state.variant];
    view(arena);
    root.replaceChildren(arena);
    if (focus) root.querySelector(`[data-choice="${focus}"]`)?.focus({preventScroll:true});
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
        const pieces = [...hand.querySelectorAll('.game-token,.card-back')];
        const arriving = (state.variant === 'number-meld' && player === side
          ? pieces.filter(piece => Number(piece.dataset.tileIndex) >= (before?.hand.length ?? 0)) : pieces)
          .slice(-Math.min(difference,7));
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
      draggedTile = null;
      if (position.variant === 'number-meld' && side !== null) {
        reconcileTray(previous,side);
        if (draft && (!active || previous?.round !== context.round || previous.player !== side
            || JSON.stringify(previous.position.groups) !== JSON.stringify(position.groups)
            || JSON.stringify(previous.position.hand) !== JSON.stringify(position.hand))) clearDraft();
      } else clearDraft();
      renderKey = key;
      lastFrame = {round:context.round,ready:context.ready,position,player:side};
      draw();
      playMotion(previous);
    }
  };
}
