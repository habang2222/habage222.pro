import {Chess} from './chess-rules-1-4-0.js';
import {Gomoku, Go, Janggi} from './board-rules.js?v=1';

const byId = id => document.getElementById(id);
const board = byId('game-board'), status = byId('game-status'), hint = byId('game-hint');
const pass = byId('game-pass'), undo = byId('game-undo'), score = byId('game-score'), resume = byId('game-resume');
const sizeSetting = byId('game-size'), size = sizeSetting.querySelector('select');
const promotion = byId('chess-promotion');
const names = {black:'흑', white:'백', w:'백', b:'흑', cho:'초', han:'한'};
const chessNames = {k:'킹', q:'퀸', r:'룩', b:'비숍', n:'나이트', p:'폰'};
const chessSymbols = {k:'♚', q:'♛', r:'♜', b:'♝', n:'♞', p:'♟'};
const janggiNames = {king:'장', guard:'사', chariot:'차', cannon:'포', horse:'마', elephant:'상', pawn:'졸'};
const hints = {
  gomoku:'흑부터 시작합니다. 가로·세로·대각선으로 돌을 다섯 개 이상 먼저 이으면 이깁니다.',
  go:'두 번 연속 쉬면 계가를 시작합니다. 죽은 돌의 무리를 눌러 표시한 뒤 계가를 완료하세요. 살아 있는 돌과 둘러싼 빈 점을 더하고 백에 6.5점을 줍니다.',
  chess:'말을 선택한 뒤 표시된 칸으로 이동하세요. 캐슬링·앙파상·폰 승격을 지원합니다.',
  janggi:'초부터 시작합니다. 기본 말 이동과 장군·외통을 적용합니다. 연속 두 번 쉬면 무승부입니다.'
};
let mode, game, selected = null, pendingPromotion = null, cells = [];

function square(x,y) { return String.fromCharCode(97 + x) + (8-y); }
function pieceAt(x,y) { return mode === 'chess' ? game.get(square(x,y)) : game.board[y][x]; }
function dimensions() {
  if (mode === 'chess') return [8,8];
  return [game.board[0].length, game.board.length];
}
function start(next) {
  mode = next;
  selected = null;
  pendingPromotion = null;
  game = {gomoku:() => new Gomoku(), go:() => new Go(Number(size.value)),
    chess:() => new Chess(), janggi:() => new Janggi()}[next]();
  document.querySelectorAll('[data-game]').forEach(button =>
    button.setAttribute('aria-pressed', String(button.dataset.game === mode)));
  sizeSetting.hidden = mode !== 'go';
  buildBoard();
  render();
}
function buildBoard() {
  const [width,height] = dimensions();
  board.className = 'game-board board-' + width + ' ' +
    (mode === 'chess' ? 'chess-board' : mode === 'janggi' ? 'grid-lines janggi-board' : 'grid-lines');
  cells = [];
  const fragment = document.createDocumentFragment();
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const cell = document.createElement('button');
      const piece = document.createElement('span');
      cell.type = 'button';
      cell.className = 'game-cell';
      cell.tabIndex = x === 0 && y === 0 ? 0 : -1;
      if ((x+y)%2) cell.classList.add('dark');
      if (x === 0) cell.classList.add('edge-left');
      if (x === width-1) cell.classList.add('edge-right');
      if (y === 0) cell.classList.add('edge-top');
      if (y === height-1) cell.classList.add('edge-bottom');
      if (mode === 'janggi' && x >= 3 && x <= 5 && (y < 3 || y > 6)) cell.classList.add('palace');
      const stars = width === 19 ? [3,9,15] : width === 13 ? [3,6,9] : [2,4,6];
      if (mode === 'go' && stars.includes(x) && stars.includes(y)) cell.classList.add('star');
      cell.addEventListener('click', () => choose(x,y));
      cell.addEventListener('focus', () => {
        board.querySelector('[tabindex="0"]')?.setAttribute('tabindex','-1');
        cell.tabIndex = 0;
      });
      cell.addEventListener('keydown', event => {
        const step = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[event.key];
        if (!step) return;
        event.preventDefault();
        const [nx,ny] = [x+step[0],y+step[1]];
        if (nx >= 0 && nx < width && ny >= 0 && ny < height) cells[ny*width+nx].cell.focus();
      });
      cell.append(piece);
      cells.push({x,y,cell,piece});
      fragment.append(cell);
    }
  }
  board.replaceChildren(fragment);
}
function chessMoves(x,y) { return game.moves({square:square(x,y),verbose:true}); }
function choose(x,y) {
  if (mode === 'go' && game.scoring) {
    game.markDead(x,y);
  } else if (mode === 'go' || mode === 'gomoku') {
    if (!game.place(x,y) && !game.winner) render('여기에는 돌을 둘 수 없습니다.');
    else render();
    return;
  } else {
    const piece = pieceAt(x,y), turn = mode === 'chess' ? game.turn() : game.turn;
    if (mode === 'chess' ? game.isGameOver() : game.winner) return;
    if ((piece?.color || piece?.side) === turn) {
      selected = selected?.x === x && selected.y === y ? null : {x,y};
    } else if (selected) {
      if (mode === 'chess') {
        const moves = chessMoves(selected.x, selected.y).filter(move => move.to === square(x,y));
        if (moves.some(move => move.promotion)) {
          pendingPromotion = {from:moves[0].from,to:moves[0].to};
          promotion.returnValue = '';
          promotion.showModal();
          return;
        }
        if (moves.length) { game.move({from:moves[0].from,to:moves[0].to}); selected = null; }
      } else if (game.move(selected.x,selected.y,x,y)) selected = null;
    }
  }
  render();
}
promotion.addEventListener('close', () => {
  if (pendingPromotion && promotion.returnValue) {
    game.move({...pendingPromotion,promotion:promotion.returnValue});
    selected = null;
  }
  pendingPromotion = null;
  render();
});

function gameStatus() {
  if (mode === 'chess') {
    const turn = game.turn();
    if (game.isCheckmate()) return names[turn === 'w' ? 'b' : 'w'] + ' 승리 · 체크메이트';
    if (game.isDraw()) return '무승부';
    return names[turn] + ' 차례' + (game.inCheck() ? ' · 체크' : '');
  }
  if (game.result) {
    const {black,white} = game.result;
    return `흑 ${black}점 · 백 ${white}점 · ${black > white ? '흑' : '백'} 승리`;
  }
  if (game.winner) return game.winner === 'draw' ? '무승부' : names[game.winner] + ' 승리';
  if (game.scoring) return '계가 중 · 죽은 돌을 눌러 표시하세요.';
  let text = names[game.turn] + ' 차례';
  if (mode === 'janggi' && game.checked) text += ' · 장군';
  if (mode === 'go') text += ` · 잡은 돌 흑 ${game.captures.black}, 백 ${game.captures.white}`;
  return text;
}
function render(prefix = '') {
  const rawTargets = selected ? mode === 'chess'
    ? chessMoves(selected.x,selected.y).map(move => move.to)
    : game.targets(selected.x,selected.y).map(({x,y}) => square(x,y)) : [];
  const targets = new Set(rawTargets);
  const last = mode === 'chess' ? game.history({verbose:true}).at(-1)?.to
    : game.last && square(game.last.x,game.last.y);
  for (const {x,y,cell,piece} of cells) {
    const occupant = pieceAt(x,y);
    const code = square(x,y);
    cell.classList.toggle('selected',selected?.x === x && selected.y === y);
    cell.classList.toggle('target',targets.has(code));
    cell.classList.toggle('last',last === code);
    let label = '빈 자리';
    piece.className = 'game-piece';
    piece.textContent = '';
    if (occupant && mode === 'chess') {
      piece.classList.add(occupant.color === 'w' ? 'white' : 'black');
      piece.textContent = chessSymbols[occupant.type];
      label = names[occupant.color] + ' ' + chessNames[occupant.type];
    } else if (occupant && mode === 'janggi') {
      piece.classList.add(occupant.side);
      piece.textContent = occupant.kind === 'king' ? names[occupant.side] : janggiNames[occupant.kind];
      label = names[occupant.side] + ' ' + janggiNames[occupant.kind];
    } else if (occupant) {
      piece.classList.add('stone',occupant);
      label = names[occupant];
      if (game.dead?.has(y * game.board.length + x)) {
        piece.classList.add('dead');
        label += ' · 죽은 돌';
      }
    }
    cell.setAttribute('aria-label',(mode === 'chess' ? code : `${x+1}열 ${y+1}행`) + ', ' + label);
  }
  status.textContent = (prefix ? prefix + ' ' : '') + gameStatus();
  hint.textContent = hints[mode];
  undo.disabled = mode === 'chess' ? !game.history().length : !game.history.length;
  pass.hidden = !['janggi','go'].includes(mode) || Boolean(game.scoring || game.winner);
  pass.disabled = mode === 'janggi' && game.checked;
  score.hidden = mode !== 'go' || !game.scoring || Boolean(game.result);
  resume.hidden = score.hidden;
}

document.querySelectorAll('[data-game]').forEach(button => button.addEventListener('click', () => {
  if (mode !== button.dataset.game) start(button.dataset.game);
}));
size.addEventListener('change', () => start('go'));
byId('game-reset').addEventListener('click', () => start(mode));
undo.addEventListener('click', () => { game.undo(); selected = null; render(); });
pass.addEventListener('click', () => { game.pass(); selected = null; render(); });
score.addEventListener('click', () => { game.score(); render(); });
resume.addEventListener('click', () => { game.resume(); render(); });
start('gomoku');
