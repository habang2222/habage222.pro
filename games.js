import {createVariantView} from './game-variants.js?v=7';

const byId = id => document.getElementById(id);
const modeNames = {gomoku:'오목', go:'바둑', chess:'체스', janggi:'장기',
  'color-rush':'우노', 'route-race':'쿼리도', 'number-meld':'루미큐브'};
const sizes = {gomoku:15, chess:8, janggi:9, 'color-rush':0, 'route-race':9, 'number-meld':0};
const colorNames = {black:'흑', white:'백', coral:'적', w:'백', b:'흑', cho:'초', han:'한',
  'jade-side':'비취', 'coral-side':'산호', 'gold-side':'금색', 'indigo-side':'남색'};
const chessNames = {k:'킹', q:'퀸', r:'룩', b:'비숍', n:'나이트', p:'폰'};
const chessSymbols = {k:'♚', q:'♛', r:'♜', b:'♝', n:'♞', p:'♟'};
const janggiNames = {king:'장', guard:'사', chariot:'차', cannon:'포', horse:'마', elephant:'상', pawn:'졸'};
const reasons = {checkmate:'체크메이트', mate:'외통', five:'오목', score:'계가', resign:'기권', draw:'무승부',
  limit:'최대 수순 도달', goal:'결승선 도착', empty:'손패 모두 사용', tiles:'남은 점수 비교'};
const hints = {
  gomoku:'가로·세로·대각선으로 돌을 다섯 개 이상 이으면 승리합니다.',
  go:'두 번 연속으로 쉬면 계가를 시작합니다. 살아 있는 돌과 집을 더하고 백에 덤 6.5점을 줍니다.',
  chess:'말을 고르면 이동할 수 있는 칸이 표시됩니다.',
  janggi:'초가 먼저 둡니다. 기본 이동·장군·외통을 적용합니다. 연속 두 번 쉬면 무승부입니다.',
  'color-rush':'색이나 숫자가 같은 카드를 내세요. 별 카드는 새 색을 고르고, +2는 다음 차례 참가자가 두 장을 뽑습니다. 먼저 손패를 비우면 승리합니다.',
  'route-race':'말을 움직이거나 장벽으로 통로 두 칸을 막으세요. 모든 참가자에게 도착 경로가 하나 이상 남아야 합니다. 반대편 가장자리에 먼저 도착하면 승리합니다.',
  'number-meld':'같은 숫자에 서로 다른 색, 또는 같은 색에 연속된 숫자 3개 이상을 내세요. 첫 등록은 24점 이상입니다. 별 타일은 같은 색 연속 조합 끝의 한 칸을 대신합니다.'
};
const controls = Object.fromEntries(['game-start','take-seat','watch-match','game-pass','game-score','game-resume',
  'game-resign','game-rematch'].map(id => [id,byId(id)]));
const lobby = byId('game-lobby'), roomPanel = byId('game-room'), board = byId('game-board');
const statusLine = byId('game-status');
const pageTitle = document.title;
const fullscreenButton = byId('match-fullscreen');
const promotion = byId('chess-promotion'), resign = byId('confirm-resign');
const banDialog = byId('confirm-ban');
const roomCodePattern = /^[A-HJ-NP-Z2-9]{8}$/;
let room = null, currentCode = null, watch = false, csrf = null, pending = false;
let routeVersion = 0, selected = null, cells = [], renderedKey = '', promotionMove = null;
let banTarget = null;
let matchFullscreen = false;
let socket, syncTimer, presenceTimer, presenceFlight, reconnectTimer, readyTimer;
let online = -1, chatVersion = -1, live = false, leaving = false, chatPending = false;
const tabId = crypto.randomUUID().replaceAll('-','');
const chatLog = byId('game-chat'), chatForm = byId('chat-form'), chatInput = byId('chat-input');
const variant = createVariantView(byId('variant-play'), data => action('variant',data));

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
    variant.reset();
    if (promotion.open) { promotionMove = null; promotion.close(); }
    if (newRound) message('');
  }
  room = next;
  renderRoom();
}
function setRoom(code, asSpectator) {
  routeVersion++;
  disconnect();
  showMatchLayout(false);
  showViewportFullscreen(false);
  if (matchFullscreen && document.fullscreenElement === document.documentElement) {
    document.exitFullscreen().catch(() => {});
  }
  variant.clear();
  currentCode = code;
  watch = asSpectator;
  selected = null;
  room = null;
  document.title = pageTitle;
  banTarget = null;
  if (banDialog.open) banDialog.close();
  if (resign.open) resign.close();
  online = chatVersion = -1;
  chatLog.replaceChildren(element('p','game-hint','아직 메시지가 없습니다.'));
  chatInput.value = '';
  chatError('');
  connection('');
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
    if (join && next.seat === null && canJoin(next)) await takeSeat();
    if (version === routeVersion) connect();
  } catch (error) {
    if (version !== routeVersion) return;
    setRoom(null,false);
    route(null,false,true);
    message(error.status === 403 ? '이 방에서 차단됐습니다.' : error.message);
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
      const modeLabel = modeNames[item.mode]+(item.mode === 'go' ? ` ${item.size}줄` : '');
      const count = item.count ?? (item.ready ? 2 : 1);
      const memberLabel = item.flexible ? `참가 신청 ${count}명` : `${count}/${item.capacity ?? 2}명`;
      info.append(element('strong','',item.name || modeLabel),
        element('p','game-hint',`${modeLabel} · ${item.host} · ${memberLabel} · ${item.finished ? '다음 판 대기 중' : item.ready ? '대국 중' : '참가 대기 중'}`));
      const actions = element('div','game-actions');
      if (canJoin(item)) actions.append(button(item.ready ? '다음 판 참가' : '참가',() => openRoom(item.code,false,true)));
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
  if (currentCode && code?.toUpperCase() !== currentCode) await leaveRoom();
  await api('/api/games/lobby').catch(() => null);
  if (code && roomCodePattern.test(code.toUpperCase())) await openRoom(code,params.get('watch') === '1',false,false);
  else { setRoom(null,false); await loadLobby(); }
}
window.addEventListener('popstate',enterFromUrl);
byId('lobby-refresh').addEventListener('click',loadLobby);
async function leaveRoom() {
  if (leaving) return;
  const previous = room;
  leaving = true;
  const inFlight = presenceFlight;
  setRoom(null,false);
  if (previous?.seat != null) {
    await inFlight?.catch(() => null);
    try { await post('/rooms/'+previous.code+'/presence',{tab:tabId,leave:true}); }
    catch (error) { if (error.status !== 404) message('연결이 끊겨 잠시 뒤 방에서 나갑니다.'); }
  }
  leaving = false;
}
byId('leave-room').addEventListener('click', async () => {
  route(null);
  await leaveRoom();
  await loadLobby();
});
byId('room-create').addEventListener('change',event => {
  if (event.target.name === 'mode') byId('game-size').hidden = event.target.value !== 'go';
});
byId('room-create').addEventListener('submit',async event => {
  event.preventDefault();
  if (pending || leaving) return;
  const form = event.currentTarget, data = new FormData(form);
  const mode = data.get('mode'), submit = form.querySelector('button');
  pending = true; submit.disabled = true;
  try {
    await api('/api/games/lobby');
    const result = await post('/rooms',{mode,size:sizes[mode] ?? Number(data.get('size')),
      public:data.get('visibility') === 'public',name:data.get('name'),tab:tabId});
    setRoom(result.code,false);
    route(result.code);
    adopt(result);
    connect();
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
    const next = await post('/rooms/'+room.code+'/join',{tab:tabId});
    if (version !== routeVersion) return;
    watch = false;
    route(room.code,false,true);
    adopt(next);
    heartbeat();
    message('');
  } catch (error) {
    if (version === routeVersion) message(error.message);
  } finally { pending = false; }
}
function canJoin(candidate) {
  return candidate.canJoin ?? !candidate.ready;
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
function roomClosed(text = '참가자가 모두 나가 방이 닫혔습니다.') {
  setRoom(null,false);
  route(null,false,true);
  message(text);
  loadLobby();
}
function receive(update) {
  if (!update) return;
  if (update.closed) { roomClosed(); return; }
  if (update.banned) { roomClosed('이 방에서 차단됐습니다.'); return; }
  const changedOnline = online !== update.online;
  online = update.online;
  if (update.room) adopt(update.room);
  else if (room && changedOnline) renderPlayers();
  if (update.chat && update.chatVersion > chatVersion) {
    chatVersion = update.chatVersion;
    renderChat(update.chat);
  }
}
function disconnect() {
  window.clearTimeout(syncTimer);
  window.clearTimeout(readyTimer);
  window.clearTimeout(reconnectTimer);
  window.clearInterval(presenceTimer);
  if (socket) { socket.close(); socket = null; }
  live = false;
}
async function pollRoom(version) {
  if (version !== routeVersion || live || !room) return;
  let delay = !document.hidden && room.ready ? 450 : 1000;
  try {
    const update = await api('/api/games/rooms/'+room.code+
      `/sync?since=${room.version}&chat=${chatVersion}&online=${online}`,{signal:AbortSignal.timeout(5000)});
    if (version !== routeVersion || live) return;
    connection('');
    receive(update);
  } catch (error) {
    if (version !== routeVersion || live) return;
    if (error.status === 404) { roomClosed(); return; }
    connection('연결이 끊겼습니다. 다시 연결 중입니다…');
    delay = 1800;
  }
  if (version === routeVersion && !live) syncTimer = window.setTimeout(() => pollRoom(version),delay);
}
function openStream(version) {
  if (version !== routeVersion || !room || socket) return;
  const url = new URL('/api/games/rooms/'+room.code+'/live',location.href);
  url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  let stream;
  try { stream = new WebSocket(url); }
  catch (_) { return; }
  socket = stream;
  readyTimer = window.setTimeout(() => stream.close(),4500);
  stream.addEventListener('message',event => {
    if (version !== routeVersion || socket !== stream) return;
    if (!live) {
      live = true;
      window.clearTimeout(syncTimer);
      window.clearTimeout(readyTimer);
      connection('');
    }
    receive(JSON.parse(event.data));
  });
  stream.addEventListener('close',() => {
    if (version !== routeVersion || socket !== stream) return;
    socket = null;
    const wasLive = live;
    live = false;
    window.clearTimeout(readyTimer);
    if (wasLive) pollRoom(version);
    reconnectTimer = window.setTimeout(() => openStream(version),8000);
  });
}
function heartbeat() {
  if (!room || room.seat === null || presenceFlight) return;
  const version = routeVersion;
  const flight = post('/rooms/'+room.code+'/presence',{tab:tabId})
    .catch(error => { if (version === routeVersion && error.status === 404) roomClosed(); })
    .finally(() => { if (presenceFlight === flight) presenceFlight = null; });
  presenceFlight = flight;
}
function connect() {
  const version = routeVersion;
  heartbeat();
  presenceTimer = window.setInterval(heartbeat,12000);
  openStream(version);
  syncTimer = window.setTimeout(() => pollRoom(version),550);
}
setInterval(() => { if (!document.hidden && !currentCode && !leaving) loadLobby(); },4500);
document.addEventListener('visibilitychange',() => {
  if (!document.hidden && currentCode) heartbeat();
});

async function action(kind, values = {}) {
  if (!room || pending || watch || room.side === null) return;
  const version = routeVersion;
  pending = true;
  try {
    const next = await post('/rooms/'+room.code+'/action',{kind,version:room.version,...values});
    if (version === routeVersion) { message(''); adopt(next); }
  } catch (error) {
    if (version === routeVersion) message(error.message);
  } finally {
    pending = false;
  }
}
controls['game-start'].addEventListener('click',async () => {
  if (!room || pending || room.seat !== 0) return;
  const version = routeVersion;
  pending = true;
  controls['game-start'].disabled = true;
  try {
    const next = await post('/rooms/'+room.code+'/start',{version:room.version,tab:tabId});
    if (version === routeVersion) { message(''); adopt(next); }
  } catch (error) {
    if (version === routeVersion) message(error.message);
  } finally {
    pending = false;
    if (version === routeVersion) renderControls();
  }
});
controls['game-pass'].addEventListener('click',() => action('pass'));
controls['game-score'].addEventListener('click',() => action('approveScore'));
controls['game-resume'].addEventListener('click',() => action('resume'));
controls['game-rematch'].addEventListener('click',() => action('rematch'));
controls['game-resign'].addEventListener('click',() => {
  byId('resign-detail').textContent = (room.position.colors.length - (room.position.out?.length ?? 0)) > 2
    ? '이번 경기에서 빠지며 남은 참가자는 계속 플레이합니다.' : '남은 참가자의 승리로 기록됩니다.';
  resign.returnValue = '';
  resign.showModal();
});
resign.addEventListener('close',() => { if (resign.returnValue === 'resign') action('resign'); });
promotion.addEventListener('close',() => {
  if (promotion.returnValue && promotionMove) action('move',{...promotionMove,promotion:promotion.returnValue});
  promotionMove = null;
});

function canPlay() {
  return !watch && room.side !== null && room.ready && !room.position.result && !room.position.out?.includes(room.side);
}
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
function seatFor(side) { return room.playSeats?.[side] ?? (side+room.round-1)%(room.capacity ?? room.names.length); }
function playerName(side) { return room.names[seatFor(side)] || '참가 대기 중'; }
function colorLabel(side) {
  if (['color-rush','number-meld'].includes(room.mode)) return `${seatFor(side)+1}번`;
  return colorNames[room.position.colors[side]];
}
function confirmBan(seat) {
  if (pending || !room?.names[seat]) return;
  banTarget = {seat,version:room.version};
  byId('ban-title').textContent = `${room.names[seat]} 님을 차단할까요?`;
  const activePlayer = room.ready && !room.position.result && (room.playSeats?.includes(seat) ?? true);
  let detail = '이 참가자는 방을 나가며 이 방에 다시 들어올 수 없습니다.';
  if (activePlayer) detail += room.flexible ? ' 현재 판은 취소되며 방장이 새 판을 시작할 수 있습니다.'
    : ' 현재 판은 취소되며 자리가 차면 새 판이 시작됩니다.';
  byId('ban-detail').textContent = detail;
  banDialog.returnValue = '';
  banDialog.showModal();
}
banDialog.addEventListener('close',async () => {
  const target = banTarget;
  banTarget = null;
  if (banDialog.returnValue !== 'ban' || !target || !room || room.seat !== 0 || pending) return;
  const version = routeVersion;
  const stopped = room.ready && !room.position.result && (room.playSeats?.includes(target.seat) ?? true);
  pending = true;
  try {
    const updated = await post('/rooms/'+room.code+'/ban',target);
    if (version === routeVersion) {
      adopt(updated);
      message(stopped ? '현재 경기를 취소했습니다. 새 참가자를 기다립니다.' : '참가자를 차단했습니다.');
    }
  } catch (error) {
    if (version === routeVersion) message(error.message);
  } finally { pending = false; }
});
function renderPlayers() {
  const {position} = room, container = byId('game-players');
  container.replaceChildren();
  const playing = position.colors.map((_,side) => ({seat:seatFor(side),side}));
  const members = room.flexible
    ? [...(room.ready ? playing : []), ...room.names.flatMap((name,seat) =>
      name && !room.playSeats.includes(seat) ? [{seat,side:null}] : [])]
    : playing;
  for (const {seat,side} of members) {
    const card = element('div','player-card');
    card.classList.toggle('on-turn',room.ready && !position.result && !position.scoring && side===position.turn);
    const color = element('span','player-color',side === null ? '대기' : colorLabel(side));
    const name = room.names[seat];
    const suffix = [seat === 0 && name ? '방장' : '',room.seat === seat ? '나' : ''].filter(Boolean).join(' · ');
    const player = element('strong','',(name || '참가 대기 중')+(suffix ? ` (${suffix})` : ''));
    const disconnected = online !== -1 && room.names[seat] && !(online & (1<<seat));
    const extra = side !== null && name && position.counts ? ` · 손패 ${position.counts[side]}개` : '';
    const total = element('span','game-hint',`${room.totals[seat]}승 ${room.losses?.[seat] ?? room.totals[1-seat] ?? 0}패` +
      extra + (position.out?.includes(side) ? ' · 기권' : disconnected ? ' · 자리 비움' : ''));
    card.append(color,player,total);
    if (room.seat === 0 && seat !== 0 && name) {
      const kick = button('차단',() => confirmBan(seat));
      kick.classList.add('ban-player');
      kick.setAttribute('aria-label',name+' 님 차단');
      card.append(kick);
    }
    container.append(card);
  }
  const queueCount = room.flexible && room.ready ? room.count-room.playSeats.length : 0;
  byId('match-history').textContent = `${room.round}번째 대국 · 무승부 ${room.totals.at(-1)}회`+
    (queueCount ? ` · 다음 판 대기 ${queueCount}명` : '');
}
function renderStatus() {
  const {position} = room, result = position.result;
  const myTurn = canPlay() && !position.scoring && position.turn === room.side;
  let text;
  if (result) {
    text = result.winner === null ? '무승부' : playerName(result.winner)+' 승리';
    if (room.side !== null && !watch && result.winner !== null) text += result.winner===room.side ? ' · 승' : ' · 패';
    if (result.reason !== 'draw') text += ' · '+reasons[result.reason];
    if (room.rematchVotes) text += ' · 재대국 응답 대기';
  } else if (!room.ready) {
    const count = room.count ?? room.names.filter(Boolean).length;
    text = room.flexible
      ? `참가자 ${count}명 · ${count < 2 ? '두 명부터 시작할 수 있습니다.' : '방장의 시작을 기다리고 있습니다.'}`
      : `참가자 ${count}/${room.names.length}명 · 모두 모이면 시작합니다.`;
  }
  else if (position.scoring) text = '계가 중 · 죽은 돌을 표시하고 양쪽이 동의해 주세요.';
  else {
    text = myTurn ? '내 차례' : playerName(position.turn)+' 차례';
    if (position.checked) text += room.mode === 'chess' ? ' · 체크' : ' · 장군';
  }
  if (statusLine.textContent !== text) statusLine.textContent = text;
  statusLine.closest('.match-status').classList.toggle('my-turn',myTurn);
  const title = myTurn ? '내 차례 · '+pageTitle : pageTitle;
  if (document.title !== title) document.title = title;
  byId('game-role').textContent = room.seat !== null && room.flexible && room.side === null
    ? (room.ready ? '다음 판 대기 · 관전 중' : '참가 대기 중')
    : watch || room.side === null ? '관전'
      : position.out?.includes(room.side) ? '기권 · 관전 중' : colorLabel(room.side)+' 참가 중';
}
function renderControls() {
  const {position} = room;
  const active = canPlay(), score = active && position.scoring, ownVote = room.seat===null ? 0 : 1<<room.seat;
  controls['game-start'].hidden = !room.flexible || room.seat !== 0 || (room.ready && !position.result);
  controls['game-start'].disabled = pending || room.count < 2;
  controls['game-start'].textContent = position.result ? '다음 판 시작' : '게임 시작';
  controls['take-seat'].hidden = room.seat === null ? !canJoin(room) : !watch;
  controls['take-seat'].textContent = room.seat === null
    ? (room.ready ? '다음 판 참가' : '대국 참가')
    : (room.side === null ? '참가 대기 보기' : '대국으로 돌아가기');
  controls['watch-match'].hidden = watch || room.seat!==null;
  controls['game-pass'].hidden = !active || position.scoring || !['go','janggi'].includes(room.mode);
  controls['game-pass'].disabled = position.turn!==room.side || Boolean(position.checked);
  controls['game-score'].hidden = !score;
  controls['game-score'].disabled = Boolean(room.scoreVotes & ownVote);
  controls['game-resume'].hidden = !score;
  controls['game-resign'].hidden = !active;
  controls['game-rematch'].hidden = room.flexible || !position.result || room.seat===null || watch;
  controls['game-rematch'].disabled = Boolean(room.rematchVotes & ownVote);
}
function renderRoom() {
  const {position} = room;
  roomPanel.hidden = false;
  showMatchLayout(room.ready);
  fullscreenButton.hidden = false;
  byId('room-name').textContent = room.name || modeNames[room.mode];
  const rulesLabel = position.variant ? ' · 사이트 규칙' : '';
  byId('room-kind').textContent = modeNames[room.mode]+rulesLabel+' · '+(room.public ? '공개 방' : '비공개 방');
  byId('room-code').textContent = room.code;
  renderStatus();
  renderPlayers();
  const preview = !room.flexible || room.ready;
  byId('board-frame').hidden = !preview || Boolean(position.variant);
  byId('variant-play').hidden = !preview || !position.variant;
  if (preview) {
    if (position.variant) variant.render(position, {
      player:watch ? null : room.side, active:canPlay() && position.turn === room.side,
      names:position.colors.map((_,side) => room.names[seatFor(side)]),
      ready:room.ready, round:room.round, version:room.version
    });
    else renderBoard();
  }
  renderControls();
  byId('game-hint').textContent = room.mode === 'route-race' && room.size === 7
    ? '말을 움직이거나 칸 사이에 장벽을 놓으세요. 반대편 가장자리에 먼저 도착하면 승리합니다.'
    : hints[room.mode];
  byId('score-card').hidden = !position.estimate;
  if (position.estimate) {
    const {black,white} = position.estimate.points;
    byId('estimated-score').textContent = `흑 ${black}점 · 백 ${white}점`;
    const approvals = Number(Boolean(room.scoreVotes&1))+Number(Boolean(room.scoreVotes&2));
    byId('score-votes').textContent = position.result?.reason === 'score' ? '계가 확정'
      : `동의 ${approvals}/2 · 죽은 돌 표시를 바꾸면 동의를 다시 받습니다.`;
  }
  chatForm.hidden = room.seat === null || watch;
  byId('chat-watch').hidden = !chatForm.hidden;
  for (const line of chatLog.children) line.classList.toggle('chat-own',Number(line.dataset.seat) === room.seat);
}

function showMatchLayout(immersive) {
  const wasImmersive = document.body.classList.contains('match-active');
  if (wasImmersive === immersive) return;
  document.body.classList.toggle('match-active',immersive);
  window.scrollTo({top:0,behavior:'instant'});
}

fullscreenButton.addEventListener('click',async () => {
  if (document.fullscreenElement) {
    await document.exitFullscreen().catch(() => {});
    return;
  }
  if (document.body.classList.contains('match-viewport')) {
    showViewportFullscreen(false);
    return;
  }
  if (document.fullscreenEnabled && document.documentElement.requestFullscreen) {
    try {
      matchFullscreen = true;
      await document.documentElement.requestFullscreen();
      return;
    } catch (_) { matchFullscreen = false; }
  }
  if (room) showViewportFullscreen(true);
});
function updateFullscreenButton() {
  const expanded = Boolean(document.fullscreenElement) || document.body.classList.contains('match-viewport');
  fullscreenButton.setAttribute('aria-pressed',String(expanded));
  fullscreenButton.textContent = expanded ? '전체 화면 닫기' : '전체 화면';
}
function showViewportFullscreen(expanded) {
  document.body.classList.toggle('match-viewport',expanded);
  updateFullscreenButton();
}
document.addEventListener('fullscreenchange',() => {
  if (!document.fullscreenElement) matchFullscreen = false;
  updateFullscreenButton();
});
document.addEventListener('keydown',event => {
  if (event.key === 'Escape' && document.body.classList.contains('match-viewport') && !document.querySelector('dialog[open]')) {
    showViewportFullscreen(false);
  }
});

function renderChat(messages) {
  const atBottom = chatLog.scrollHeight-chatLog.scrollTop-chatLog.clientHeight < 36;
  const existing = new Set(Array.from(chatLog.children, row => row.dataset.id));
  const included = new Set(messages.map(item => String(item.id)));
  for (const child of Array.from(chatLog.children)) {
    if (!included.has(child.dataset.id)) child.remove();
  }
  for (const item of messages) {
    if (existing.has(String(item.id))) continue;
    const line = element('article',room.seat === item.seat ? 'chat-line chat-own' : 'chat-line');
    line.dataset.id = item.id;
    line.dataset.seat = item.seat;
    const header = element('header');
    const date = new Date(item.sent*1000);
    const time = element('time','',date.toLocaleTimeString('ko-KR',{hour:'2-digit',minute:'2-digit'}));
    time.dateTime = date.toISOString();
    header.append(element('strong','',item.name),time);
    line.append(header,element('p','',item.body));
    chatLog.append(line);
  }
  if (!messages.length) chatLog.append(element('p','game-hint','아직 메시지가 없습니다.'));
  if (atBottom || messages.at(-1)?.seat === room.seat) chatLog.scrollTop = chatLog.scrollHeight;
}
function chatError(text) {
  const error = byId('chat-error');
  error.textContent = text;
  error.hidden = !text;
}
chatForm.addEventListener('submit',async event => {
  event.preventDefault();
  if (!room || watch || room.seat === null || chatPending || !chatInput.value.trim()) return;
  const version = routeVersion, body = chatInput.value;
  chatPending = true;
  const send = chatForm.querySelector('button');
  send.disabled = true;
  chatError('');
  try {
    await post('/rooms/'+room.code+'/chat',{body});
    if (version === routeVersion && chatInput.value === body) chatInput.value = '';
  } catch (error) {
    if (version === routeVersion) chatError(error.message);
  } finally {
    chatPending = false;
    send.disabled = false;
  }
});
enterFromUrl();
