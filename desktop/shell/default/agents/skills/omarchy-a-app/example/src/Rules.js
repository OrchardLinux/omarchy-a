.pragma library

// The game's rules, kept apart from the window so they can be tested without
// a display. Cells are {x, y}; the snake is an array from tail to head.

var UP = { x: 0, y: -1 }
var DOWN = { x: 0, y: 1 }
var LEFT = { x: -1, y: 0 }
var RIGHT = { x: 1, y: 0 }

function same(a, b) {
  return a.x === b.x && a.y === b.y
}

// A turn straight back into the snake's own neck is ignored rather than
// fatal: on a touch screen a swipe that overshoots shouldn't end the game.
function canTurn(current, wanted) {
  return !(current.x === -wanted.x && current.y === -wanted.y) && !same(current, wanted)
}

// The head's next cell, and what happens there. The tail moves out of the
// way in the same step unless the snake is growing, so chasing it is safe.
function step(snake, direction, food, cols, rows) {
  var head = snake[snake.length - 1]
  var next = { x: head.x + direction.x, y: head.y + direction.y }
  if (next.x < 0 || next.y < 0 || next.x >= cols || next.y >= rows)
    return { next: next, dead: true, ate: false }
  var ate = food !== null && same(next, food)
  var from = ate ? 0 : 1
  for (var i = from; i < snake.length; i++)
    if (same(snake[i], next)) return { next: next, dead: true, ate: false }
  return { next: next, dead: false, ate: ate }
}

// A free cell for the food, picked evenly among the free ones; null when the
// snake fills the board. random() is Math.random unless a test passes its own.
function freeCell(snake, cols, rows, random) {
  var taken = {}
  for (var i = 0; i < snake.length; i++) taken[snake[i].x + "," + snake[i].y] = true
  var free = []
  for (var y = 0; y < rows; y++)
    for (var x = 0; x < cols; x++)
      if (!taken[x + "," + y]) free.push({ x: x, y: y })
  if (free.length === 0) return null
  return free[Math.floor((random || Math.random)() * free.length)]
}

// Three cells long, in the middle, heading right.
function start(cols, rows) {
  var y = Math.floor(rows / 2)
  var x = Math.floor(cols / 2) - 1
  return [{ x: x - 1, y: y }, { x: x, y: y }, { x: x + 1, y: y }]
}

// Milliseconds a step: brisk from the start, quicker with every bite, and
// never so fast that a swipe can't keep up.
function interval(score) {
  return Math.max(75, 150 - score * 3)
}

// For node, which runs the tests; QML ignores it.
if (typeof module !== "undefined") module.exports = {
  UP: UP, DOWN: DOWN, LEFT: LEFT, RIGHT: RIGHT, same: same, canTurn: canTurn,
  step: step, freeCell: freeCell, start: start, interval: interval
}
