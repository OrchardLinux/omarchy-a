// node tests/rules.test.js — the rules without a display. QML's .pragma line
// isn't JavaScript, so it's dropped before the file is loaded.
const fs = require("fs")
const path = require("path")
const vm = require("vm")
const assert = require("assert")

const source = fs.readFileSync(path.join(__dirname, "../src/Rules.js"), "utf8").replace(/^\.pragma library\n/, "")
const sandbox = { module: { exports: {} } }
vm.runInNewContext(source, sandbox)
const R = sandbox.module.exports

const tests = {
  "moves one cell in its direction"() {
    const r = R.step([{ x: 1, y: 1 }, { x: 2, y: 1 }], R.RIGHT, null, 10, 10)
    assert.deepStrictEqual([r.next.x, r.next.y, r.dead, r.ate], [3, 1, false, false])
  },
  "a wall ends the game"() {
    assert.ok(R.step([{ x: 8, y: 0 }, { x: 9, y: 0 }], R.RIGHT, null, 10, 10).dead)
    assert.ok(R.step([{ x: 0, y: 1 }, { x: 0, y: 0 }], R.UP, null, 10, 10).dead)
  },
  "running into itself ends the game"() {
    // A loop whose head turns into its own body.
    const snake = [{ x: 1, y: 2 }, { x: 1, y: 1 }, { x: 2, y: 1 }, { x: 3, y: 1 }, { x: 3, y: 2 }, { x: 2, y: 2 }]
    assert.ok(R.step(snake, R.UP, null, 10, 10).dead)
  },
  "chasing its own tail is safe, as the tail moves away"() {
    const snake = [{ x: 1, y: 1 }, { x: 2, y: 1 }, { x: 2, y: 2 }, { x: 1, y: 2 }]
    assert.ok(!R.step(snake, R.UP, null, 10, 10).dead)
  },
  "but not while growing into it"() {
    const snake = [{ x: 1, y: 1 }, { x: 2, y: 1 }, { x: 2, y: 2 }, { x: 1, y: 2 }]
    assert.ok(R.step(snake, R.UP, { x: 1, y: 1 }, 10, 10).dead)
  },
  "eating the food"() {
    assert.ok(R.step([{ x: 1, y: 1 }], R.RIGHT, { x: 2, y: 1 }, 10, 10).ate)
  },
  "no turning straight back"() {
    assert.ok(!R.canTurn(R.RIGHT, R.LEFT))
    assert.ok(!R.canTurn(R.UP, R.UP))
    assert.ok(R.canTurn(R.RIGHT, R.UP))
  },
  "food lands only on a free cell"() {
    const snake = [{ x: 0, y: 0 }, { x: 1, y: 0 }, { x: 0, y: 1 }]
    for (let i = 0; i < 20; i++) {
      const cell = R.freeCell(snake, 2, 2, () => i / 20)
      assert.deepStrictEqual([cell.x, cell.y], [1, 1])
    }
    assert.strictEqual(R.freeCell([{ x: 0, y: 0 }], 1, 1), null)
  },
  "starts three long in the middle"() {
    const s = R.start(15, 21)
    assert.strictEqual(s.length, 3)
    assert.deepStrictEqual([s[2].x, s[2].y], [7, 10])
  },
  "speeds up, to a limit"() {
    assert.strictEqual(R.interval(0), 150)
    assert.ok(R.interval(10) < R.interval(0))
    assert.strictEqual(R.interval(1000), 75)
  },
}

let failed = 0
for (const [name, test] of Object.entries(tests)) {
  try { test(); console.log("ok  ", name) } catch (e) { failed++; console.log("FAIL", name, "\n     ", e.message) }
}
process.exit(failed ? 1 : 0)
