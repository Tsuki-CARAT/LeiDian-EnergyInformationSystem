// Run the #16 TypeScript adapter and the map's actual Gaussian filter, without a browser.
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { createInterface } from 'node:readline'

const [, , client, tmp] = process.argv
const src = resolve(client, 'dashboard/src')
const course = readFileSync(join(src, 'course.ts'), 'utf8')
const map = readFileSync(join(src, 'components/CourseMap.vue'), 'utf8')
const smooth = map.match(/function smooth\(data:number\[\],sigma:number\)\{[\s\S]*?\n\s*\}(?=\s*function draw\()/)
assert(smooth, '大屏平滑函数发生变化，需重新核对')
const sample = pathToFileURL(resolve(client, 'model_training/mock/probability_frame.mock.json'))
const moduleFile = join(tmp, 'client.mts')
// Node requires a JSON import attribute. Leave adapt and smooth unchanged.
writeFileSync(moduleFile, course.replace(/^import sample from [^\n]+/m,
  "import sample from '" + sample.href + "' with { type: 'json' }") + '\nexport ' + smooth[0])
const { adapt, smooth: filter } = await import(pathToFileURL(moduleFile).href)
const lines = createInterface({ input: process.stdin, crlfDelay: Infinity })
for await (const line of lines) {
  const { frame, meta, rank, actual, metrics, lines: ledger } = JSON.parse(line)
  const original = frame.probability_grid.flat()
  const view = adapt(frame)
  assert(!view.mock && view.time === meta.frame_time)
  const y = actual.flat()
  for (const [threshold, sigma, opacity] of [[.05, 0, 1], [.35, 1.2, .9], [.95, 3, .2]]) {
    const display = filter(view.probability, sigma)
    assert(display.every(v => Number.isFinite(opacity * Math.min(1, .15 + v / Math.max(.01, threshold)))))
    assert.deepEqual(view.probability, original)
    for (const row of rank) {
      const [cells, voltage, faults] = ledger[row.line_id]
      const values = cells.map(c => view.probability[c])
      const mean = values.reduce((a, b) => a + b, 0) / values.length
      const score = mean * (voltage / 10) * (1 + Math.min(faults, 5) * .04)
      assert(Math.abs(score - row.risk_score) < 1e-7)
      assert.equal(values.filter(v => v >= .35).length, row.exposed_towers)
      assert.equal(score >= .5 ? '红' : score >= .35 ? '橙' : score >= .2 ? '黄' : '蓝', row.risk_level)
    }
    const table = [0, 0, 0, 0]
    for (const [id, p] of view.probability.entries()) {
      table[2 * Number(y[id] > 0) + Number(p >= meta.threshold)]++
    }
    assert.deepEqual(table, [metrics.tn, metrics.fp, metrics.fn, metrics.tp])
  }
  console.log('ok')
}
