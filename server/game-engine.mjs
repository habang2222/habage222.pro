import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';

const site = process.argv[2];
const {Gomoku, Go, Janggi} = await import(pathToFileURL(join(site, 'board-rules.js')));
const {Chess} = await import(pathToFileURL(join(site, 'chess-rules-1-4-0.js')));
const {mode, size, history, action, side, snapshot, capacity = 2} = JSON.parse(readFileSync(0, 'utf8'));
const chess = mode === 'chess';
const go = mode === 'go';
const colors = chess ? ['w','b'] : mode === 'janggi' ? ['cho','han']
  : capacity === 3 ? ['black','white','coral'] : ['black','white'];
const game = {gomoku:() => new Gomoku(colors), go:() => new Go(size), chess:() => new Chess(), janggi:() => new Janggi()}[mode]();
const turn = () => colors.indexOf(chess ? game.turn() : game.turn);
const at = (x,y) => String.fromCharCode(97 + x) + (8-y);
const coords = square => ({x:square.charCodeAt(0)-97,y:8-Number(square[1])});
const width = chess ? 8 : game.board[0].length, height = chess ? 8 : game.board.length;
const valid = (x,y) => Number.isInteger(x) && Number.isInteger(y) && x >= 0 && x < width && y >= 0 && y < height;
let moveCount = 0, recent = [];
let last = null;
const out = new Set();

function remember(event) {
  moveCount++;
  recent.push(event);
  if (recent.length > 20) recent.shift();
}

function outcome() {
  if (out.size === capacity-1) return {winner:colors.findIndex((_, side) => !out.has(side)), reason:'resign'};
  if (chess && game.isCheckmate()) return {winner:1-turn(), reason:'checkmate'};
  if (chess && game.isDraw()) return {winner:null, reason:'draw'};
  if (go && game.result) return {winner:game.result.black > game.result.white ? 0 : 1, reason:'score'};
  if (game.winner) return {winner:game.winner === 'draw' ? null : colors.indexOf(game.winner),
    reason:game.winner === 'draw' ? 'draw' : mode === 'gomoku' ? 'five' : 'mate'};
  return null;
}

function apply(move, actor) {
  if (outcome() || out.has(actor)) return false;
  const {kind, x, y, toX, toY, promotion} = move;
  if (kind === 'resign' && mode === 'gomoku' && capacity === 3) {
    out.add(actor);
    while (out.has(turn())) game.turn = colors[(turn()+1) % capacity];
    return true;
  }
  if (go && game.scoring) {
    if (kind === 'dead' && valid(x,y) && game.board[y][x]) game.markDead(x,y);
    else if (kind === 'resume') game.resume();
    else if (kind === 'score') game.score();
    else return false;
    return true;
  }
  if (actor !== turn()) return false;
  if (kind === 'pass' && (go || mode === 'janggi')) {
    if (game.pass() === false) return false;
    remember({side:actor, pass:true});
    return true;
  }
  if (kind !== 'move' || !valid(x,y)) return false;
  if (mode === 'gomoku' || go) {
    if (!game.place(x,y)) return false;
    while (out.has(turn())) game.turn = colors[(turn()+1) % capacity];
    last = {x,y};
    remember({side:actor, x, y});
    return true;
  }
  if (!valid(toX,toY)) return false;
  if (chess) {
    if (promotion !== undefined && !['q','r','b','n'].includes(promotion)) return false;
    const from = at(x,y), to = at(toX,toY);
    try { game.move({from,to,promotion}); }
    catch (_) { return false; }
  } else if (!game.move(x,y,toX,toY)) return false;
  last = {x:toX,y:toY,fromX:x,fromY:y};
  remember({side:actor,x:toX,y:toY,fromX:x,fromY:y});
  return true;
}

if (go && snapshot) {
  Object.assign(game, {
    board: snapshot.board, turn: snapshot.colors[snapshot.turn], captures: snapshot.captures,
    passes: snapshot._goPasses, keys: new Set(snapshot._goKeys), dead: new Set(snapshot.dead),
    scoring: snapshot.scoring
  });
  last = snapshot.last;
  moveCount = snapshot.moveCount;
  recent = snapshot.recent || [];
} else {
  for (const move of history) {
    if (!apply(move,move.side)) throw new Error('Invalid stored board move');
  }
}
if (action && !apply(action,side)) {
  process.stdout.write(JSON.stringify({invalid:true}));
} else {
  const moves = {};
  const result = outcome();
  if (!result && chess) {
    for (const move of game.moves({verbose:true})) {
      const from = coords(move.from);
      (moves[`${from.x},${from.y}`] ??= []).push({...coords(move.to), promotion:move.promotion});
    }
  } else if (!result && mode === 'janggi') {
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const targets = game.targets(x,y);
        if (targets.length) moves[`${x},${y}`] = targets;
      }
    }
  }
  process.stdout.write(JSON.stringify({
    board:chess ? game.board().map(row => row.map(piece => piece && ({kind:piece.type, side:piece.color}))) : game.board,
    turn:turn(), width, height, colors, legal:moves, result, last, out:[...out],
    winLine:game.winLine, checked:chess ? game.inCheck() : game.checked,
    scoring:Boolean(go && game.scoring), captures:game.captures,
    dead:go ? [...game.dead] : [], estimate:go && game.scoring ? game.estimate() : null,
    moveCount, recent, ...(go && {_goKeys:[...game.keys], _goPasses:game.passes})
  }));
}
