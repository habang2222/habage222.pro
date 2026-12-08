export function emptyBoard(width, height = width) {
  return Array.from({length: height}, () => Array(width).fill(null));
}

export class Gomoku {
  constructor(colors = ['black', 'white']) {
    this.board = emptyBoard(15);
    this.colors = colors;
    this.turn = colors[0];
    this.winner = null;
    this.last = null;
    this.winLine = null;
    this.history = [];
  }

  place(x, y) {
    if (this.winner || this.board[y][x]) return false;
    const color = this.turn;
    this.history.push({x, y, color});
    this.board[y][x] = color;
    this.last = {x, y};
    for (const [dx, dy] of [[1,0],[0,1],[1,1],[1,-1]]) {
      let from = 0, to = 0;
      while (this.board[y + (from-1)*dy]?.[x + (from-1)*dx] === color) from--;
      while (this.board[y + (to+1)*dy]?.[x + (to+1)*dx] === color) to++;
      if (to - from + 1 >= 5) {
        this.winner = color;
        this.winLine = [{x:x+from*dx,y:y+from*dy},{x:x+to*dx,y:y+to*dy}];
        break;
      }
    }
    if (!this.winner && this.history.length === 225) this.winner = 'draw';
    this.turn = this.colors[(this.colors.indexOf(color) + 1) % this.colors.length];
    return true;
  }

  undo() {
    const move = this.history.pop();
    if (!move) return false;
    this.board[move.y][move.x] = null;
    this.turn = move.color;
    this.last = this.history.at(-1) || null;
    this.winner = null;
    this.winLine = null;
    return true;
  }
}

function neighbors(board, x, y) {
  return [[x - 1,y],[x + 1,y],[x,y - 1],[x,y + 1]].filter(([cx,cy]) => board[cy]?.[cx] !== undefined);
}

function group(board, x, y) {
  const value = board[y][x], points = [[x,y]];
  const seen = new Set([y * board.length + x]), edges = new Set();
  for (const [cx,cy] of points) {
    for (const [nx,ny] of neighbors(board,cx,cy)) {
      const adjacent = board[ny][nx], index = ny * board.length + nx;
      if (adjacent !== value) edges.add(adjacent);
      else if (!seen.has(index)) { seen.add(index); points.push([nx,ny]); }
    }
  }
  return {points, edges};
}

function boardKey(board) {
  return board.map(row => row.map(value => value?.[0] ?? '-').join('')).join('');
}

export class Go {
  constructor(size = 19) {
    this.board = emptyBoard(size);
    this.turn = 'black';
    this.history = [];
    this.keys = new Set([boardKey(this.board)]);
    this.last = null;
    this.passes = 0;
    this.scoring = false;
    this.result = null;
    this.captures = {black:0, white:0};
    this.dead = new Set();
  }

  remember(key = null) {
    this.history.push({board:this.board, turn:this.turn, last:this.last, passes:this.passes,
      captures:{...this.captures}, key});
  }

  place(x, y) {
    if (this.scoring || this.board[y][x]) return false;
    const next = this.board.map(row => row.slice());
    next[y][x] = this.turn;
    let captured = 0;
    for (const [nx, ny] of neighbors(next, x, y)) {
      if (next[ny][nx] && next[ny][nx] !== this.turn) {
        const chain = group(next,nx,ny);
        if (!chain.edges.has(null)) {
          for (const [cx,cy] of chain.points) next[cy][cx] = null;
          captured += chain.points.length;
        }
      }
    }
    if (!group(next,x,y).edges.has(null)) return false;
    const key = boardKey(next);
    if (this.keys.has(key)) return false;
    this.remember(key);
    this.keys.add(key);
    this.board = next;
    this.captures[this.turn] += captured;
    this.last = {x, y};
    this.passes = 0;
    this.flip();
    return true;
  }

  flip() { this.turn = this.turn === 'black' ? 'white' : 'black'; }

  pass() {
    if (this.scoring) return;
    this.remember();
    this.flip();
    this.passes++;
    this.scoring = this.passes === 2;
  }

  markDead(x,y) {
    if (this.result || !this.scoring || !this.board[y][x]) return;
    const remove = this.dead.has(y * this.board.length + x);
    for (const [cx,cy] of group(this.board,x,y).points) {
      const key = cy * this.board.length + cx;
      if (remove) this.dead.delete(key);
      else this.dead.add(key);
    }
  }

  estimate() {
    const size = this.board.length, visited = new Set();
    const settled = this.board.map((row,y) => row.map((stone,x) => this.dead.has(y*size+x) ? null : stone));
    const points = {black:0, white:6.5};
    const territory = {black:[], white:[]};
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const stone = settled[y][x];
        if (stone) points[stone]++;
        else if (!visited.has(y*size+x)) {
          const region = group(settled,x,y);
          for (const [cx,cy] of region.points) visited.add(cy*size+cx);
          if (region.edges.size === 1) {
            const [color] = region.edges;
            points[color] += region.points.length;
            territory[color].push(...region.points.map(([cx,cy]) => cy*size+cx));
          }
        }
      }
    }
    return {points, territory};
  }

  score() {
    this.result = this.estimate().points;
  }

  resume() {
    if (!this.scoring) return;
    this.scoring = false;
    this.passes = 0;
    this.dead.clear();
    this.result = null;
  }

  undo() {
    const previous = this.history.pop();
    if (!previous) return false;
    this.resume();
    if (previous.key) this.keys.delete(previous.key);
    const {board, turn, last, passes, captures} = previous;
    Object.assign(this,{board,turn,last,passes,captures});
    return true;
  }
}

const PALACE = [
  [[3,0],[4,1],[5,2]], [[5,0],[4,1],[3,2]],
  [[3,7],[4,8],[5,9]], [[5,7],[4,8],[3,9]]
];
const otherSide = side => side === 'cho' ? 'han' : 'cho';
const palaceOf = (side,x,y) => x >= 3 && x <= 5 && (side === 'cho' ? y >= 7 && y <= 9 : y >= 0 && y <= 2);

function diagonalPath(x,y,toX,toY) {
  for (const line of PALACE) {
    const a = line.findIndex(([cx,cy]) => cx === x && cy === y);
    const b = line.findIndex(([cx,cy]) => cx === toX && cy === toY);
    if (a >= 0 && b >= 0) return line.slice(Math.min(a,b)+1,Math.max(a,b));
  }
  return null;
}

function clearOrthogonalPath(x,y,toX,toY) {
  if (x !== toX && y !== toY) return null;
  const dx = Math.sign(toX-x), dy = Math.sign(toY-y), path = [];
  for (let cx = x+dx, cy = y+dy; cx !== toX || cy !== toY; cx += dx, cy += dy) path.push([cx,cy]);
  return path;
}

function pieceMove(board,x,y,toX,toY) {
  const piece = board[y][x], target = board[toY]?.[toX];
  if (!piece || target === undefined || target?.side === piece.side || (x === toX && y === toY)) return false;
  const dx = toX-x, dy = toY-y, ax = Math.abs(dx), ay = Math.abs(dy);
  const sx = Math.sign(dx), sy = Math.sign(dy), forwards = piece.side === 'cho' ? -1 : 1;
  const straight = ax+ay === 1;
  const diagonal = ax && ay ? diagonalPath(x,y,toX,toY) : null;
  switch (piece.kind) {
    case 'king':
    case 'guard':
      return palaceOf(piece.side,toX,toY) && (straight || diagonal?.length === 0);
    case 'pawn':
      return (ay === 0 && ax === 1) || (ax === 0 && dy === forwards)
        || (ax === 1 && dy === forwards && diagonal?.length === 0 && palaceOf(otherSide(piece.side),toX,toY));
    case 'horse':
      if (!((ax === 2 && ay === 1) || (ax === 1 && ay === 2))) return false;
      return ax === 2 ? !board[y][x+sx] : !board[y+sy][x];
    case 'elephant':
      if (ax === 3 && ay === 2) return !board[y][x+sx] && !board[y+sy][x+2*sx];
      if (ax === 2 && ay === 3) return !board[y+sy][x] && !board[y+2*sy][x+sx];
      return false;
    case 'chariot':
    case 'cannon': {
      const path = clearOrthogonalPath(x,y,toX,toY) ?? diagonal;
      if (path === null) return false;
      const screens = path.map(([cx,cy]) => board[cy][cx]).filter(Boolean);
      return piece.kind === 'chariot' ? screens.length === 0
        : screens.length === 1 && screens[0].kind !== 'cannon' && target?.kind !== 'cannon';
    }
    default: return false;
  }
}

function locateKing(board,side) {
  for (let y = 0; y < 10; y++) {
    const x = board[y].findIndex(piece => piece?.kind === 'king' && piece.side === side);
    if (x >= 0) return [x,y];
  }
  return null;
}

function inCheck(board,side) {
  const king = locateKing(board,side);
  return !king || board.some((row,y) => row.some((piece,x) => piece?.side === otherSide(side) &&
    pieceMove(board,x,y,...king)));
}

function legalMove(board,side,x,y,toX,toY) {
  if (board[y][x]?.side !== side || board[toY]?.[toX]?.kind === 'king' ||
      !pieceMove(board,x,y,toX,toY)) return false;
  const next = board.map(row => row.slice());
  next[toY][toX] = next[y][x];
  next[y][x] = null;
  return inCheck(next,side) ? false : next;
}

export class Janggi {
  constructor() {
    this.board = emptyBoard(9,10);
    for (const [side,y,dy] of [['han',0,1],['cho',9,-1]]) {
      const back = ['chariot','horse','elephant','guard',null,'guard','elephant','horse','chariot'];
      this.board[y] = back.map(kind => kind && ({kind,side}));
      this.board[y+dy][4] = {kind:'king',side};
      for (const x of [1,7]) this.board[y+2*dy][x] = {kind:'cannon',side};
      for (const x of [0,2,4,6,8]) this.board[y+3*dy][x] = {kind:'pawn',side};
    }
    this.turn = 'cho';
    this.last = null;
    this.winner = null;
    this.passes = 0;
    this.history = [];
  }

  get checked() { return inCheck(this.board,this.turn); }

  targets(x,y) {
    const result = [];
    if (this.winner || this.board[y][x]?.side !== this.turn) return result;
    for (let ty = 0; ty < 10; ty++) {
      for (let tx = 0; tx < 9; tx++) {
        if (legalMove(this.board,this.turn,x,y,tx,ty)) result.push({x:tx,y:ty});
      }
    }
    return result;
  }

  remember() {
    this.history.push({board:this.board, turn:this.turn, last:this.last, passes:this.passes});
  }

  move(x,y,toX,toY) {
    if (this.winner) return false;
    const next = legalMove(this.board,this.turn,x,y,toX,toY);
    if (!next) return false;
    this.remember();
    this.board = next;
    this.last = {x:toX,y:toY};
    this.passes = 0;
    this.turn = otherSide(this.turn);
    if (this.checked && !this.board.some((row,cy) =>
      row.some((piece,cx) => piece?.side === this.turn && this.targets(cx,cy).length))) {
      this.winner = otherSide(this.turn);
    }
    return true;
  }

  pass() {
    if (this.checked || this.winner) return false;
    this.remember();
    this.turn = otherSide(this.turn);
    this.passes++;
    if (this.passes === 2) this.winner = 'draw';
    return true;
  }

  undo() {
    const previous = this.history.pop();
    if (!previous) return false;
    Object.assign(this, previous, {winner:null});
    return true;
  }
}
