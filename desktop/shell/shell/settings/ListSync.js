.pragma library

// Keeps a ListModel equal to a list of plain rows without rebuilding it.
// A Repeater over a new JavaScript array builds every delegate again, so a
// list that changes often (Wi-Fi signal while scanning, Bluetooth devices
// while searching) lost the row under the finger and the page's height with
// it: touches went nowhere and the page jumped. Here rows that stay, matched
// by `key`, keep their delegate and only their changed fields are set; new
// rows are inserted, gone ones removed, all in `rows`' order.
//
// Every row must carry the same fields, primitives only (strings, numbers,
// booleans): a ListModel's roles take their type from the first row.
function sync(model, rows, key) {
  var list = rows || []
  var wanted = Object.create(null)
  for (var i = 0; i < list.length; i++) wanted[String(list[i][key])] = true
  for (var r = model.count - 1; r >= 0; r--) {
    if (!wanted[String(model.get(r)[key])]) model.remove(r)
  }
  for (var j = 0; j < list.length; j++) {
    var row = list[j]
    var at = -1
    for (var k = j; k < model.count; k++) {
      if (String(model.get(k)[key]) === String(row[key])) { at = k; break }
    }
    if (at < 0) {
      model.insert(j, row)
      continue
    }
    if (at !== j) model.move(at, j, 1)
    var current = model.get(j)
    for (var field in row) {
      if (current[field] !== row[field]) model.setProperty(j, field, row[field])
    }
  }
}
