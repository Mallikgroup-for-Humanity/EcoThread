const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const startMarker = "    function optimizeSource(src) {";
const endMarker = "\n    function runOptimizer()";
const start = html.indexOf(startMarker);
const end = html.indexOf(endMarker, start);
assert.notEqual(start, -1, "optimizer function must be present in index.html");
assert.notEqual(end, -1, "optimizer function must end before runOptimizer");

const optimizeSource = new Function(
  `${html.slice(start, end)}\nreturn optimizeSource;`
)();

const appendResult = optimizeSource(
  "items = []\nfor i in range(10):\n    items.append(i * 2)"
);
assert.equal(appendResult.out, "items = [i * 2 for i in range(10)]");

const rangeResult = optimizeSource(
  "for index_2 in range(len(items_1)):\n    print(index_2)"
);
assert.ok(rangeResult.findings.some((finding) => finding.includes("range(len(...))")));
assert.ok(rangeResult.findings.some((finding) => finding.includes("Found 1 print()")));

const concatResult = optimizeSource(
  "for row in rows:\n    report += str(row)\nreport += 'done'"
);
assert.ok(
  concatResult.findings.some((finding) => finding.includes("string concatenation"))
);

const indentResult = optimizeSource(
  "if ready:\n    if ready:\n        if ready:\n            value = 1"
);
assert.ok(indentResult.findings.some((finding) => finding.includes("Deep nesting")));

const largeResult = optimizeSource("value = 1\n".repeat(50000));
assert.equal(largeResult.score, 100);
assert.deepEqual(largeResult.findings, [
  "No major anti-patterns detected in this snippet. Code structure is clean.",
]);
