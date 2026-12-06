import QtQuick
import "../src/Rules.js" as R

// The rules' tests under qml6, for a device without node:
//   QT_QPA_PLATFORM=offscreen qml6 tests/rules_test.qml
// Prints ok/FAIL per test and exits 1 when any fails.
QtObject {
  function same(a, b) { return a.x === b.x && a.y === b.y }
  function check(name, condition) {
    console.warn((condition ? "ok   " : "FAIL ") + name)
    return condition
  }

  Component.onCompleted: {
    var all = true
    var r = R.step([{ x: 1, y: 1 }, { x: 2, y: 1 }], R.RIGHT, null, 10, 10)
    all = check("moves one cell in its direction", r.next.x === 3 && r.next.y === 1 && !r.dead && !r.ate) && all
    all = check("a wall ends the game", R.step([{ x: 8, y: 0 }, { x: 9, y: 0 }], R.RIGHT, null, 10, 10).dead
      && R.step([{ x: 0, y: 1 }, { x: 0, y: 0 }], R.UP, null, 10, 10).dead) && all
    var loop = [{ x: 1, y: 2 }, { x: 1, y: 1 }, { x: 2, y: 1 }, { x: 3, y: 1 }, { x: 3, y: 2 }, { x: 2, y: 2 }]
    all = check("running into itself ends the game", R.step(loop, R.UP, null, 10, 10).dead) && all
    var ring = [{ x: 1, y: 1 }, { x: 2, y: 1 }, { x: 2, y: 2 }, { x: 1, y: 2 }]
    all = check("chasing its own tail is safe", !R.step(ring, R.UP, null, 10, 10).dead) && all
    all = check("but not while growing into it", R.step(ring, R.UP, { x: 1, y: 1 }, 10, 10).dead) && all
    all = check("eating the food", R.step([{ x: 1, y: 1 }], R.RIGHT, { x: 2, y: 1 }, 10, 10).ate) && all
    all = check("no turning straight back", !R.canTurn(R.RIGHT, R.LEFT) && !R.canTurn(R.UP, R.UP) && R.canTurn(R.RIGHT, R.UP)) && all
    var free = true
    for (var i = 0; i < 20; i++) free = free && same(R.freeCell([{ x: 0, y: 0 }, { x: 1, y: 0 }, { x: 0, y: 1 }], 2, 2, function() { return i / 20 }), { x: 1, y: 1 })
    all = check("food lands only on a free cell", free && R.freeCell([{ x: 0, y: 0 }], 1, 1) === null) && all
    var s = R.start(15, 21)
    all = check("starts three long in the middle", s.length === 3 && same(s[2], { x: 7, y: 10 })) && all
    all = check("speeds up, to a limit", R.interval(0) === 150 && R.interval(10) < 150 && R.interval(1000) === 75) && all
    Qt.exit(all ? 0 : 1)
  }
}
