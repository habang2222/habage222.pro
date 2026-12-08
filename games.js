const byId = id => document.getElementById(id);
const modeNames = {gomoku:'오목', go:'바둑', chess:'체스', janggi:'장기'};
const sizes = {gomoku:15, chess:8, janggi:9};
const colorNames = {black:'흑', white:'백', w:'백', b:'흑', cho:'초', han:'한'};
const chessNames = {k:'킹', q:'퀸', r:'룩', b:'비숍', n:'나이트', p:'폰'};
const chessSymbols = {k:'♚', q:'♛', r:'♜', b:'♝', n:'♞', p:'♟'};
const janggiNames = {king:'장', guard:'사', chariot:'차', cannon:'포', horse:'마', elephant:'상', pawn:'졸'};
const reasons = {checkmate:'체크메이트', mate:'외통', five:'오목', score:'계가', resign:'기권', draw:'무승부', limit:'최대 수순 도달'};
const hints = {
  gomoku:'가로·세로·대각선으로 돌을 다섯 개 이상 이으면 승리합니다.',
  go:'두 번 연속으로 쉬면 계가를 시작합니다. 살아 있는 돌과 집을 더하고 백에 덤 6.5점을 줍니다.',
  chess:'말을 고르면 이동할 수 있는 칸이 표시됩니다.',
  janggi:'초가 먼저 둡니다. 기본 이동·장군·외통을 적용합니다. 연속 두 번 쉬면 무승부입니다.'
};
const controls = Object.fromEntries(['take-seat','watch-match','game-pass','game-score','game-resume',
  'game-resign','game-rematch'].map(id => [id,byId(id)]));
const lobby = byId('game-lobby'), roomPanel = byId('game-room'), board = byId('game-board');
const promotion = byId('chess-promotion'), resign = byId('confirm-resign');
const roomCodePattern = /^[A-HJ-NP-Z2-9]{8}$/;
let room = null, currentCode = null, watch = false, csrf = null, pending = false, polling = false;
let routeVersion = 0, selected = null, cells = [], renderedKey = '', promotionMove = null;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function button(text, handler) {
  const node = element('button','game-button',text);
  node.type = 'button';
  node.addEventListener('click',handler);
  return node;
}
function message(text) {
  const node = byId('game-message');
  node.textContent = text;
  node.hidden = !text;
}
function connection(text) {
  const node = byId('room-connection');
  node.textContent = text;
  node.hidden = !text;
}

async function api(path, options = {}) {
  const response = await fetch(path,{cache:'no-store', ...options});
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (response.ok) return body;
  const error = new Error(response.status === 404 ? '방을 찾을 수 없습니다. 초대 코드를 확인해 주세요.'
    : body.error || '서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.');
  error.status = response.status;
  throw error;
}
async function post(path,data) {
  for (let attempt = 0; attempt < 2; attempt++) {
    if (!csrf) csrf = (await api('/api/session')).csrfToken;
    try {
      return await api('/api/games'+path,{method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
        body:JSON.stringify(data)});
    } catch (error) {
      if (error.status !== 403 || attempt) throw error;
      csrf = null;
    }
  }
}
window.addEventListener('habang:session',event => { csrf = event.detail?.csrfToken; });

function route(nextCode, asSpectator = false, replace = false) {
  const url = new URL(location.href);
  url.search = '';
  if (nextCode) url.searchParams.set('room',nextCode);
  if (asSpectator) url.searchParams.set('watch','1');
  history[replace ? 'replaceState' : 'pushState'](null,'',url);
}
function adopt(next) {
  if (!next || next.code !== currentCode || (room && next.version < room.version)) return;
  if (!room || next.version !== room.version) {
    const newRound = room && room.round !== next.round;
    selected = null;
    if (promotion.open) { promotionMove = null; promotion.close(); }
    if (newRound) message('');
  }
  room = next;
  renderRoom();
}
function setRoom(code, asSpectator) {
  routeVersion++;
  currentCode = code;
  watch = asSpectator;
  selected = null;
  room = null;
  lobby.hidden = Boolean(code);
  roomPanel.hidden = true;
  message('');
}
async function openRoom(code, asSpectator = false, join = false, changeUrl = true) {
  code = code.trim().toUpperCase();
  if (!roomCodePattern.test(code)) { message('8자리 초대 코드를 확인해 주세요.'); return; }
  setRoom(code,asSpectator);
  const version = routeVersion;
  try {
    const next = await api('/api/games/rooms/'+code);
    if (version !== routeVersion) return;
    if (changeUrl) route(code,asSpectator);
    adopt(next);
    if (join && next.seat === null && !next.ready) await takeSeat();
  } catch (error) {
    if (version !== routeVersion) return;
    setRoom(null,false);
    route(null,false,true);
    message(error.message);
    loadLobby();
  }
}
async function loadLobby() {
  const version = routeVersion;
  try {
    const data = await api('/api/games/lobby');
    if (version !== routeVersion || currentCode) return;
    const container = byId('public-rooms');
    container.replaceChildren();
    if (!data.rooms.length) container.append(element('p','game-hint','열려 있는 공개 방이 없습니다.'));
    for (const item of data.rooms) {
      const row = element('article','lobby-room');
      const info = element('div','lobby-room-info');
      info.append(element('strong','',modeNames[item.mode]+(item.mode === 'go' ? ` ${item.size}줄` : '')),
        element('p','game-hint',`${item.host} · ${item.finished ? '대국 종료' : item.ready ? '대국 중' : '상대 대기 중'}`));
      const actions = element('div','game-actions');
      if (!item.ready) actions.append(button('참가',() => openRoom(item.code,false,true)));
      actions.append(button('관전',() => openRoom(item.code,true)));
      row.append(info,actions);
      container.append(row);
    }
  } catch (error) {
    if (version === routeVersion && !currentCode) byId('public-rooms').replaceChildren(element('p','game-hint',error.message));
  }
}
async function enterFromUrl() {
  const params = new URLSearchParams(location.search);
  const code = params.get('room');
  await api('/api/games/lobby').catch(() => null);
  if (code && roomCodePattern.test(code.toUpperCase())) await openRoom(code,params.get('watch') === '1',false,false);
  else { setRoom(null,false); await loadLobby(); }
}
window.addEventListener('popstate',enterFromUrl);
byId('lobby-refresh').addEventListener('click',loadLobby);
byId('leave-room').addEventListener('click', () => {
  setRoom(null,false);
  route(null);
  loadLobby();
});
byId('room-create').addEventListener('change',event => {
  if (event.target.name === 'mode') byId('game-size').hidden = event.target.value !== 'go';
});
byId('room-create').addEventListener('submit',async event => {
  event.preventDefault();
  if (pending) return;
  const form = event.currentTarget, data = new FormData(form);
  const mode = data.get('mode'), submit = form.querySelector('button');
  pending = true; submit.disabled = true;
  try {
    await api('/api/games/lobby');
    const result = await post('/rooms',{mode,size:sizes[mode] || Number(data.get('size')),public:data.get('visibility') === 'public'});
    setRoom(result.code,false);
    route(result.code);
    adopt(result);
  } catch (error) { message(error.message); }
  finally { pending = false; submit.disabled = false; }
});
byId('room-join').addEventListener('submit',event => {
  event.preventDefault();
  openRoom(new FormData(event.currentTarget).get('code'));
});

async function takeSeat() {
  if (!room || pending) return;
  if (room.seat !== null) {
    watch = false;
    route(room.code,false,true);
    renderRoom();
    return;
  }
  const version = routeVersion;
  pending = true;
  try {
    const next = await post('/rooms/'+room.code+'/join',{});
    if (version !== routeVersion) return;
    watch = false;
    route(room.code,false,true);
    adopt(next);
    message('');
  } catch (error) {
    if (version === routeVersion) message(error.message);
  } finally { pending = false; }
}
controls['take-seat'].addEventListener('click',takeSeat);
controls['watch-match'].addEventListener('click',() => {
  if (!room) return;
  watch = true;
  route(room.code,true,true);
  renderRoom();
});
byId('copy-room').addEventListener('click',async () => {
  const link = new URL(location.pathname,location.origin);
  link.searchParams.set('room',room.code);
  try { await navigator.clipboard.writeText(link.href); message('초대 링크를 복사했습니다.'); }
  catch (_) { message('초대 코드 '+room.code+'를 상대에게 보내 주세요.'); }
});
async function pollRoom() {
  if (!room || polling || pending) return;
  polling = true;
  const version = routeVersion;
  try {
    const next = await api('/api/games/rooms/'+room.code+'?since='+room.version);
    if (version === routeVersion) { connection(''); adopt(next); }
  } catch (error) {
    if (version === routeVersion) connection(error.status === 404 ? '방의 보관 기간이 끝났습니다.' : '연결이 끊겼습니다. 다시 연결 중입니다…');
  } finally { polling = false; }
}
let lobbyTick = 0;
setInterval(() => {
  if (document.hidden) return;
  if (currentCode) pollRoom();
  else if (++lobbyTick % 6 === 0) loadLobby();
},1400);
document.addEventListener('visibilitychange',() => {
  if (!document.hidden && currentCode) pollRoom();
});

async function action(kind, values = {}) {
  if (!room || pending || watch || room.seat === null) return;
  const version = routeVersion;
  pending = true;
  try {
    const next = await post('/rooms/'+room.code+'/action',{kind,version:room.version,...values});
    if (version === routeVersion) { message(''); adopt(next); }
  } catch (error) {
    if (version === routeVersion) message(error.message);
  } finally {
    pending = false;
    if (version === routeVersion) pollRoom();
  }
}
controls['game-pass'].addEventListener('click',() => action('pass'));
controls['game-score'].addEventListener('click',() => action('approveScore'));
controls['game-resume'].addEventListener('click',() => action('resume'));
controls['game-rematch'].addEventListener('click',() => action('rematch'));
controls['game-resign'].addEventListener('click',() => { resign.returnValue = ''; resign.showModal(); });
resign.addEventListener('close',() => { if (resign.returnValue === 'resign') action('resign'); });
promotion.addEventListener('close',() => {
  if (promotion.returnValue && promotionMove) action('move',{...promotionMove,promotion:promotion.returnValue});
  promotionMove = null;
});

function canPlay() { return !watch && room.seat !== null && room.ready && !room.position.result; }
function choose(x,y) {
  const {position,mode} = room;
  if (!canPlay() || pending) return;
  if (position.scoring) { if (position.board[y][x]) action('dead',{x,y}); return; }
  if (position.turn !== room.side) return;
  if (mode === 'go' || mode === 'gomoku') {
    if (!position.board[y][x]) action('move',{x,y});
    return;
  }
  if (position.legal[`${x},${y}`]?.length) {
    selected = selected?.x === x && selected.y === y ? null : {x,y};
    renderBoard();
    return;
  }
  if (!selected) return;
  const targets = position.legal[`${selected.x},${selected.y}`];
  const legal = targets.filter(target => target.x === x && target.y === y);
  if (!legal.length) { selected = null; renderBoard(); return; }
  const values = {...selected,toX:x,toY:y};
  if (legal.some(target => target.promotion)) {
    promotionMove = values;
    promotion.returnValue = '';
    promotion.showModal();
  } else action('move',values);
}
function pieceLabel(occupant) {
  if (!occupant) return '빈 자리';
  if (typeof occupant === 'string') return colorNames[occupant];
  return colorNames[occupant.side]+' '+(room.mode === 'chess' ? chessNames[occupant.kind] : janggiNames[occupant.kind]);
}
function notation(x,y) {
  const {position,mode} = room;
  if (mode === 'chess') return String.fromCharCode(97+x)+(8-y);
  if (mode === 'go') return String.fromCharCode(65+x+(x>=8 ? 1 : 0))+(position.height-y);
  return `${x+1}열 ${y+1}행`;
}
function buildBoard() {
  const {width,height} = room.position;
  const flip = room.side === 1 && !watch && ['chess','janggi'].includes(room.mode);
  renderedKey = `${room.mode}-${width}-${flip}`;
  board.className = `game-board size-${width} ${room.mode}-board`;
  cells = [];
  const fragment = document.createDocumentFragment();
  for (let row = 0; row < height; row++) {
    for (let column = 0; column < width; column++) {
      const x = flip ? width-1-column : column, y = flip ? height-1-row : row;
      const cell = button('', () => choose(x,y));
      cell.className = 'game-cell';
      cell.tabIndex = row===0 && column===0 ? 0 : -1;
      if ((x+y)%2) cell.classList.add('dark');
      if (x===0) cell.classList.add('edge-left');
      if (x===width-1) cell.classList.add('edge-right');
      if (y===0) cell.classList.add('edge-top');
      if (y===height-1) cell.classList.add('edge-bottom');
      if (flip) {
        cell.classList.toggle('edge-left',column===0); cell.classList.toggle('edge-right',column===width-1);
        cell.classList.toggle('edge-top',row===0); cell.classList.toggle('edge-bottom',row===height-1);
      }
      if (room.mode === 'janggi' && x>=3 && x<=5 && (y<3 || y>6)) cell.classList.add('palace');
      const stars = width===19 ? [3,9,15] : width===13 ? [3,6,9] : [2,4,6];
      if (room.mode === 'go' && stars.includes(x) && stars.includes(y)) cell.classList.add('star');
      cell.addEventListener('focus',() => {
        board.querySelector('[tabindex="0"]')?.setAttribute('tabindex','-1');
        cell.tabIndex = 0;
      });
      cell.addEventListener('keydown',event => {
        const delta = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[event.key];
        if (!delta) return;
        event.preventDefault();
        const cx = column+delta[0], cy = row+delta[1];
        if (cx>=0 && cx<width && cy>=0 && cy<height) cells[cy*width+cx].cell.focus();
      });
      const piece = element('span','game-piece');
      cell.append(piece);
      fragment.append(cell);
      cells.push({cell,piece,x,y});
    }
  }
  board.replaceChildren(fragment);
}
function drawWinLine(position) {
  const canvas = byId('win-line');
  canvas.hidden = !position.winLine;
  if (canvas.hidden) return;
  canvas.width = canvas.height = position.width*70;
  const ctx = canvas.getContext('2d');
  const [start,end] = position.winLine;
  ctx.lineCap = 'round';
  for (const [color,width] of [['#092c30cc',19],['#58f1c9',10]]) {
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.moveTo(start.x*70+35,start.y*70+35);
    ctx.lineTo(end.x*70+35,end.y*70+35);
    ctx.stroke();
  }
}
function renderBoard() {
  const {position,mode} = room;
  const flip = room.side === 1 && !watch && ['chess','janggi'].includes(mode);
  if (renderedKey !== `${mode}-${position.width}-${flip}`) buildBoard();
  const targetList = selected ? position.legal[`${selected.x},${selected.y}`] || [] : [];
  const targets = new Set(targetList.map(({x,y}) => y*position.width+x));
  const dead = new Set(position.dead);
  const blackTerritory = new Set(position.estimate?.territory.black);
  const whiteTerritory = new Set(position.estimate?.territory.white);
  for (const {x,y,cell,piece} of cells) {
    const occupant = position.board[y][x], key = y*position.width+x;
    cell.classList.toggle('selected',selected?.x===x && selected.y===y);
    cell.classList.toggle('legal-target',targets.has(key));
    if (position.last) cell.classList.toggle('last',position.last.x===x && position.last.y===y);
    else cell.classList.remove('last');
    cell.classList.toggle('marked-dead',dead.has(key));
    cell.classList.toggle('territory-black',blackTerritory.has(key));
    cell.classList.toggle('territory-white',whiteTerritory.has(key));
    piece.className = 'game-piece';
    piece.textContent = '';
    if (typeof occupant === 'string') piece.classList.add('stone',occupant);
    else if (occupant) {
      piece.classList.add(occupant.side);
      piece.textContent = mode === 'chess' ? chessSymbols[occupant.kind]
        : occupant.kind === 'king' ? colorNames[occupant.side] : janggiNames[occupant.kind];
    }
    cell.setAttribute('aria-label',notation(x,y)+', '+pieceLabel(occupant)+(dead.has(key) ? ', 죽은 돌' : ''));
  }
  drawWinLine(position);
}
function seatFor(side) { return room.round%2 ? side : 1-side; }
function playerName(side) { return room.names[seatFor(side)] || '상대 대기 중'; }
function renderPlayers() {
  const {position} = room, container = byId('game-players');
  container.replaceChildren();
  for (const side of [0,1]) {
    const seat = seatFor(side);
    const card = element('div','player-card');
    card.classList.toggle('on-turn',room.ready && !position.result && !position.scoring && side===position.turn);
    const color = element('span','player-color',colorNames[position.colors[side]]);
    const player = element('strong','',playerName(side)+(room.seat===seat ? ' (나)' : ''));
    const total = element('span','game-hint',`${room.totals[seat]}승 ${room.totals[1-seat]}패`);
    card.append(color,player,total);
    container.append(card);
  }
  byId('match-history').textContent = `${room.round}번째 대국 · 무승부 ${room.totals[2]}회`;
}
function renderStatus() {
  const {position} = room, result = position.result;
  let text;
  if (result) {
    text = result.winner === null ? '무승부' : playerName(result.winner)+' 승리';
    if (room.side !== null && !watch && result.winner !== null) text += result.winner===room.side ? ' · 승' : ' · 패';
    if (result.reason !== 'draw') text += ' · '+reasons[result.reason];
    if (room.rematchVotes) text += ' · 재대국 응답 대기';
  } else if (!room.ready) text = '상대가 들어오면 대국을 시작합니다.';
  else if (position.scoring) text = '계가 중 · 죽은 돌을 표시하고 양쪽이 동의해 주세요.';
  else {
    text = colorNames[position.colors[position.turn]]+' 차례';
    if (canPlay() && position.turn===room.side) text += ' · 내 차례';
    if (position.checked) text += room.mode === 'chess' ? ' · 체크' : ' · 장군';
  }
  byId('game-status').textContent = text;
  byId('game-role').textContent = watch || room.seat===null ? '관전'
    : colorNames[position.colors[room.side]]+'으로 참가 중';
}
function renderControls() {
  const {position} = room;
  const active = canPlay(), score = active && position.scoring, ownVote = room.seat===null ? 0 : 1<<room.seat;
  controls['take-seat'].hidden = room.seat === null ? room.ready : !watch;
  controls['take-seat'].textContent = room.seat===null ? '대국 참가' : '대국으로 돌아가기';
  controls['watch-match'].hidden = watch || room.seat!==null;
  controls['game-pass'].hidden = !active || position.scoring || !['go','janggi'].includes(room.mode);
  controls['game-pass'].disabled = position.turn!==room.side || Boolean(position.checked);
  controls['game-score'].hidden = !score;
  controls['game-score'].disabled = Boolean(room.scoreVotes & ownVote);
  controls['game-resume'].hidden = !score;
  controls['game-resign'].hidden = !active;
  controls['game-rematch'].hidden = !position.result || room.seat===null || watch;
  controls['game-rematch'].disabled = Boolean(room.rematchVotes & ownVote);
}
function renderRoom() {
  const {position} = room;
  roomPanel.hidden = false;
  byId('room-kind').textContent = modeNames[room.mode]+' · '+(room.public ? '공개 방' : '비공개 방');
  byId('room-code').textContent = room.code;
  renderStatus();
  renderPlayers();
  renderBoard();
  renderControls();
  byId('game-hint').textContent = hints[room.mode];
  byId('score-card').hidden = !position.estimate;
  if (position.estimate) {
    const {black,white} = position.estimate.points;
    byId('estimated-score').textContent = `흑 ${black}점 · 백 ${white}점`;
    const approvals = Number(Boolean(room.scoreVotes&1))+Number(Boolean(room.scoreVotes&2));
    byId('score-votes').textContent = position.result?.reason === 'score' ? '계가 확정'
      : `동의 ${approvals}/2 · 죽은 돌 표시를 바꾸면 동의를 다시 받습니다.`;
  }
  const list = byId('game-moves');
  list.start = Math.max(1,position.moveCount-position.recent.length+1);
  list.replaceChildren(...position.recent.map(move => {
    const label = move.pass ? '한 수 쉬기' : move.fromX===undefined ? notation(move.x,move.y)
      : notation(move.fromX,move.fromY)+' → '+notation(move.x,move.y);
    return element('li','',colorNames[position.colors[move.side]]+' · '+label);
  }));
  byId('no-moves').hidden = Boolean(position.recent.length);
  list.scrollTop = list.scrollHeight;
}
enterFromUrl();
